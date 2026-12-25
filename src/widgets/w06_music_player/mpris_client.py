"""Async MPRIS2 D-Bus watcher & PipeWire/WirePlumber audio helper for Widget 06."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"
MPRIS_PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
MPRIS_ROOT_IFACE = "org.mpris.MediaPlayer2"
DBUS_PROPS_IFACE = "org.freedesktop.DBus.Properties"

# Static standard MPRIS2 + Properties introspection XML.
# Chromium/Helium/Electron omit org.freedesktop.DBus.Properties from dynamic XML introspection;
# using static introspection guarantees 100% compatibility across all players.
STATIC_MPRIS2_XML = """
<node>
  <interface name="org.freedesktop.DBus.Properties">
    <method name="Get">
      <arg name="interface" direction="in" type="s"/>
      <arg name="propname" direction="in" type="s"/>
      <arg name="value" direction="out" type="v"/>
    </method>
    <method name="Set">
      <arg name="interface" direction="in" type="s"/>
      <arg name="propname" direction="in" type="s"/>
      <arg name="value" direction="in" type="v"/>
    </method>
    <method name="GetAll">
      <arg name="interface" direction="in" type="s"/>
      <arg name="props" direction="out" type="a{sv}"/>
    </method>
    <signal name="PropertiesChanged">
      <arg name="interface" type="s"/>
      <arg name="changed_properties" type="a{sv}"/>
      <arg name="invalidated_properties" type="as"/>
    </signal>
  </interface>
  <interface name="org.mpris.MediaPlayer2">
    <property name="Identity" type="s" access="read"/>
  </interface>
  <interface name="org.mpris.MediaPlayer2.Player">
    <method name="Next"/>
    <method name="Previous"/>
    <method name="Pause"/>
    <method name="PlayPause"/>
    <method name="Stop"/>
    <method name="Play"/>
    <method name="Seek">
      <arg name="Offset" direction="in" type="x"/>
    </method>
    <method name="SetPosition">
      <arg name="TrackId" direction="in" type="o"/>
      <arg name="Position" direction="in" type="x"/>
    </method>
    <signal name="Seeked">
      <arg name="Position" type="x"/>
    </signal>
    <property name="PlaybackStatus" type="s" access="read"/>
    <property name="LoopStatus" type="s" access="readwrite"/>
    <property name="Shuffle" type="b" access="readwrite"/>
    <property name="Metadata" type="a{sv}" access="read"/>
    <property name="Volume" type="d" access="readwrite"/>
    <property name="Position" type="x" access="read"/>
    <property name="CanGoNext" type="b" access="read"/>
    <property name="CanGoPrevious" type="b" access="read"/>
    <property name="CanPlay" type="b" access="read"/>
    <property name="CanPause" type="b" access="read"/>
    <property name="CanSeek" type="b" access="read"/>
  </interface>
</node>
"""

# Lower index = higher priority
PLAYER_PRIORITY: tuple[str, ...] = (
    "shapeless_storyboard",
    "spotify",
    "firefox",
    "mpv",
    "elisa",
    "amberol",
    "vlc",
    "chromium",
)

LOOP_STATUS_ORDER: tuple[str, ...] = ("None", "Playlist", "Track")

_YT_WATCH_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.|music\.)?youtube\.com/watch\?(?:[^#\s]*&)?v=([A-Za-z0-9_-]{11})(?:[&#/\s]|$)"
)
_YT_SHORT_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.)?youtu\.be/([A-Za-z0-9_-]{11})(?:[?&#/\s]|$)"
)
_YT_PATH_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.|music\.)?youtube\.com/(?:shorts|embed|live|v)/([A-Za-z0-9_-]{11})(?:[?&#/\s]|$)"
)
_YT_ART_RE = re.compile(
    r"(?:https?://)?(?:i\d*\.ytimg\.com|img\.youtube\.com)/vi(?:_webp)?/([A-Za-z0-9_-]{11})(?:/|[?&#]|$)"
)


def extract_youtube_video_id(track_url: str, art_url: str, track_id: str = "") -> str:
    """Extract an 11-character YouTube video ID from MPRIS URL/artwork/track_id metadata."""
    for candidate in (track_url or "", track_id or ""):
        text = candidate.strip()
        if not text:
            continue
        for pattern in (_YT_WATCH_RE, _YT_SHORT_URL_RE, _YT_PATH_RE):
            m = pattern.search(text)
            if m:
                return m.group(1)

    art = (art_url or "").strip()
    if art:
        m = _YT_ART_RE.search(art)
        if m:
            return m.group(1)
    return ""


def _unwrap(val: Any) -> Any:
    """Unwrap dbus-next Variant recursively."""
    while hasattr(val, "value") and type(val).__name__ == "Variant":
        val = val.value
    if isinstance(val, dict):
        return {k: _unwrap(v) for k, v in val.items()}
    if isinstance(val, list):
        return [_unwrap(v) for v in val]
    return val


def player_priority_rank(bus_name: str, playback_status: str = "Stopped") -> tuple[int, int, str]:
    """Compute sort key for MPRIS players (smaller = higher priority).

    Playing players outrank paused/stopped ones, and within the same status
    Spotify > Firefox > mpv > others.
    """
    short = bus_name.removeprefix(MPRIS_PREFIX).lower()
    base = short.split(".", 1)[0]
    playing_rank = 0 if playback_status == "Playing" else (1 if playback_status == "Paused" else 2)
    prio_rank = len(PLAYER_PRIORITY)
    for idx, token in enumerate(PLAYER_PRIORITY):
        if token in base or token in short:
            prio_rank = idx
            break
    return (playing_rank, prio_rank, bus_name)


def friendly_player_name(bus_name: str, identity: str = "") -> str:
    if identity:
        return identity
    short = bus_name.removeprefix(MPRIS_PREFIX)
    base = short.split(".", 1)[0]
    if base.lower() == "mpv":
        return "mpv"
    return base.capitalize() if base else "Player"


def parse_wpctl_sinks(output: str) -> list[dict[str, Any]]:
    """Parse ``wpctl status`` output into a list of audio sink descriptors."""
    sinks: list[dict[str, Any]] = []
    in_audio = False
    in_sinks = False

    sink_re = re.compile(
        r"^\s*[\u2502|\s]*(\*)?\s*(\d+)\.\s+(.+?)(?:\s+\[vol:\s*([0-9.]+)(?:\s+MUTED)?\])?\s*$"
    )
    for raw_line in output.splitlines():
        stripped = raw_line.strip()
        if stripped == "Audio":
            in_audio = True
            in_sinks = False
            continue
        if in_audio and stripped in ("Video", "Settings"):
            in_audio = False
            in_sinks = False
            continue
        if not in_audio:
            continue

        if "Sinks:" in stripped:
            in_sinks = True
            continue
        if in_sinks and (
            "Sink endpoints:" in stripped
            or "Sources:" in stripped
            or "Source endpoints:" in stripped
            or "Streams:" in stripped
            or "Filters:" in stripped
            or stripped in ("", "\u2502")
        ):
            if "Sinks:" not in stripped and any(
                hdr in stripped
                for hdr in ("Sink endpoints:", "Sources:", "Source endpoints:", "Streams:", "Filters:")
            ):
                in_sinks = False
            continue

        if in_sinks:
            m = sink_re.match(raw_line)
            if m:
                is_default = bool(m.group(1))
                sink_id = int(m.group(2))
                name = m.group(3).strip()
                vol = float(m.group(4)) if m.group(4) else 1.0
                sinks.append(
                    {
                        "id": sink_id,
                        "name": name,
                        "is_default": is_default,
                        "volume": max(0.0, min(1.5, vol)),
                    }
                )
    return sinks


def parse_wpctl_volume(output: str) -> tuple[float, bool] | None:
    """Parse ``wpctl get-volume @DEFAULT_AUDIO_SINK@`` output into (volume, muted)."""
    m = re.search(r"Volume:\s*([0-9.]+)(\s+\[MUTED\])?", output)
    if not m:
        return None
    return float(m.group(1)), bool(m.group(2))


class PipeWireHelper:
    """Async PipeWire / WirePlumber CLI wrapper via ``wpctl``."""

    def __init__(self, wpctl_bin: str | None = None) -> None:
        self._wpctl = wpctl_bin or shutil.which("wpctl")

    def is_available(self) -> bool:
        return bool(self._wpctl and shutil.which(self._wpctl))

    async def _run(self, *args: str) -> tuple[int, str]:
        exe = self._wpctl or shutil.which("wpctl")
        if not exe:
            return 127, ""
        try:
            proc = await asyncio.create_subprocess_exec(
                exe,
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=3.0)
            return proc.returncode or 0, stdout.decode("utf-8", errors="replace")
        except Exception:
            logger.debug("wpctl command failed: %s", args, exc_info=True)
            return 1, ""

    async def list_sinks(self) -> list[dict[str, Any]]:
        rc, out = await self._run("status")
        if rc != 0 or not out:
            return []
        return parse_wpctl_sinks(out)

    async def set_default_sink(self, sink_id: int) -> bool:
        rc, _ = await self._run("set-default", str(int(sink_id)))
        return rc == 0

    async def get_volume(self) -> tuple[float, bool] | None:
        rc, out = await self._run("get-volume", "@DEFAULT_AUDIO_SINK@")
        if rc != 0:
            return None
        return parse_wpctl_volume(out)

    async def set_volume(self, volume: float) -> bool:
        clamped = max(0.0, min(1.0, float(volume)))
        rc, _ = await self._run("set-volume", "@DEFAULT_AUDIO_SINK@", f"{clamped:.2f}")
        return rc == 0


@dataclass
class MprisTrackState:
    """Snapshot of the active MPRIS2 media player state."""

    player_bus_name: str = ""
    player_name: str = ""
    playback_status: str = "Stopped"
    title: str = ""
    artist: str = ""
    album: str = ""
    art_url: str = ""
    art_local_path: str = ""
    track_id: str = ""
    track_url: str = ""
    youtube_video_id: str = ""
    codec_info: str = ""
    length_us: int = 0
    position_us: int = 0
    volume: float = 1.0
    shuffle: bool = False
    loop_status: str = "None"
    can_go_next: bool = True
    can_go_previous: bool = True
    can_play: bool = True
    can_pause: bool = True
    can_seek: bool = True
    updated_at: float = field(default_factory=time.monotonic)

    @property
    def has_player(self) -> bool:
        return bool(self.player_bus_name)

    @property
    def is_playing(self) -> bool:
        return self.playback_status == "Playing"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


StateCallback = Callable[[MprisTrackState], Awaitable[None] | None]


class MprisClient:
    """Async ``dbus-next`` MPRIS2 controller with graceful headless fallback."""

    def __init__(
        self,
        on_state_changed: StateCallback | None = None,
        art_cache_dir: Path | None = None,
        pipewire: PipeWireHelper | None = None,
    ) -> None:
        self._on_state_changed = on_state_changed
        self._art_cache_dir = art_cache_dir or (
            Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
            / "smart-widgets"
            / "album_art"
        )
        self.pipewire = pipewire or PipeWireHelper()
        self.state = MprisTrackState()

        self._bus: Any = None
        self._dbus_available: bool = False
        self._players: dict[str, dict[str, Any]] = {}
        self._active_bus_name: str = ""
        self._active_proxy: Any = None
        self._active_player_iface: Any = None
        self._active_props_iface: Any = None
        self._active_props_cb: Any = None
        self._active_seeked_cb: Any = None
        self._poll_task: asyncio.Task[None] | None = None
        self._art_task: asyncio.Task[None] | None = None
        self._running: bool = False

    @property
    def dbus_available(self) -> bool:
        return self._dbus_available

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        try:
            from dbus_next import BusType
            from dbus_next.aio import MessageBus

            self._bus = await MessageBus(bus_type=BusType.SESSION).connect()
            self._dbus_available = True
        except Exception as exc:
            logger.info("Session D-Bus unavailable (%s); MPRIS2 running in headless fallback", exc)
            self._dbus_available = False
            self._bus = None
            return

        try:
            intro = await self._bus.introspect("org.freedesktop.DBus", "/org/freedesktop/DBus")
            dbus_obj = self._bus.get_proxy_object(
                "org.freedesktop.DBus", "/org/freedesktop/DBus", intro
            )
            dbus_iface = dbus_obj.get_interface("org.freedesktop.DBus")
            dbus_iface.on_name_owner_changed(self._on_name_owner_changed)
            names = await dbus_iface.call_list_names()
            for name in names:
                if name.startswith(MPRIS_PREFIX):
                    await self._inspect_player(name)
            await self._select_best_player()
        except Exception:
            logger.debug("Failed initial MPRIS2 enumeration", exc_info=True)

        self._poll_task = asyncio.create_task(self._position_poll_loop())

    async def stop(self) -> None:
        self._running = False
        for task in (self._poll_task, self._art_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._poll_task = None
        self._art_task = None
        if self._bus is not None:
            try:
                self._bus.disconnect()
            except Exception:
                pass
            self._bus = None
        self._dbus_available = False

    def _on_name_owner_changed(self, name: str, old_owner: str, new_owner: str) -> None:
        if not name.startswith(MPRIS_PREFIX):
            return
        if not new_owner:
            self._players.pop(name, None)
            if name == self._active_bus_name:
                self._active_bus_name = ""
                self._active_player_iface = None
                self._active_props_iface = None
                self._active_proxy = None
            asyncio.create_task(self._select_best_player())
        elif new_owner and not old_owner:
            asyncio.create_task(self._on_player_appeared(name))

    async def _on_player_appeared(self, bus_name: str) -> None:
        await self._inspect_player(bus_name)
        await self._select_best_player()

    async def _inspect_player(self, bus_name: str) -> None:
        if self._bus is None:
            return
        try:
            from dbus_next import introspection as dbus_intro  # type: ignore[import-not-found]

            node = dbus_intro.Node.parse(STATIC_MPRIS2_XML)
            proxy = self._bus.get_proxy_object(bus_name, MPRIS_OBJECT_PATH, node)
            props_iface = proxy.get_interface(DBUS_PROPS_IFACE)
            root_props: dict[str, Any] = {}
            try:
                root_props = _unwrap(await props_iface.call_get_all(MPRIS_ROOT_IFACE))
            except Exception:
                pass
            player_props = _unwrap(await props_iface.call_get_all(MPRIS_PLAYER_IFACE))
            self._players[bus_name] = {
                "identity": str(root_props.get("Identity", "")),
                "playback_status": str(player_props.get("PlaybackStatus", "Stopped")),
            }
        except Exception:
            logger.debug("Could not inspect MPRIS player %s", bus_name, exc_info=True)

    async def _select_best_player(self) -> None:
        if not self._players:
            self._active_bus_name = ""
            self._active_proxy = None
            self._active_player_iface = None
            self._active_props_iface = None
            self.state = MprisTrackState()
            await self._emit_state()
            return

        best_name = min(
            self._players.keys(),
            key=lambda n: player_priority_rank(n, self._players[n].get("playback_status", "Stopped")),
        )
        if best_name == self._active_bus_name and self._active_player_iface is not None:
            return

        if self._bus is None:
            return
        try:
            from dbus_next import introspection as dbus_intro  # type: ignore[import-not-found]

            node = dbus_intro.Node.parse(STATIC_MPRIS2_XML)
            proxy = self._bus.get_proxy_object(best_name, MPRIS_OBJECT_PATH, node)
            player_iface = proxy.get_interface(MPRIS_PLAYER_IFACE)
            props_iface = proxy.get_interface(DBUS_PROPS_IFACE)
            root_props: dict[str, Any] = {}
            try:
                root_props = _unwrap(await props_iface.call_get_all(MPRIS_ROOT_IFACE))
            except Exception:
                pass
            player_props = _unwrap(await props_iface.call_get_all(MPRIS_PLAYER_IFACE))

            if self._active_props_iface is not None and self._active_props_cb is not None:
                try:
                    self._active_props_iface.off_properties_changed(self._active_props_cb)
                except Exception:
                    pass
            if self._active_player_iface is not None and self._active_seeked_cb is not None:
                try:
                    self._active_player_iface.off_seeked(self._active_seeked_cb)
                except Exception:
                    pass

            self._active_bus_name = best_name
            self._active_proxy = proxy
            self._active_player_iface = player_iface
            self._active_props_iface = props_iface

            def _props_cb(
                iface_name: str,
                changed: dict[str, Any],
                invalidated: list[str],
                _bus: str = best_name,
            ) -> None:
                if _bus != self._active_bus_name:
                    return
                self._on_properties_changed(iface_name, changed, invalidated)

            def _seeked_cb(pos_us: int, _bus: str = best_name) -> None:
                if _bus != self._active_bus_name:
                    return
                self._on_seeked(pos_us)

            self._active_props_cb = _props_cb
            self._active_seeked_cb = _seeked_cb
            props_iface.on_properties_changed(_props_cb)
            if hasattr(player_iface, "on_seeked"):
                player_iface.on_seeked(_seeked_cb)

            self._apply_mpris_props(best_name, root_props, player_props)
            await self._emit_state()
        except Exception:
            logger.debug("Failed binding active MPRIS player %s", best_name, exc_info=True)

    def _on_seeked(self, position_us: int) -> None:
        self.state.position_us = max(0, int(position_us))
        self.state.updated_at = time.monotonic()
        asyncio.create_task(self._emit_state())

    def _on_properties_changed(
        self, iface_name: str, changed: dict[str, Any], _invalidated: list[str]
    ) -> None:
        if iface_name != MPRIS_PLAYER_IFACE or not self._active_bus_name:
            return
        unwrapped = _unwrap(changed)
        self._apply_mpris_props(self._active_bus_name, {}, unwrapped)
        if "PlaybackStatus" in unwrapped and self._active_bus_name in self._players:
            self._players[self._active_bus_name]["playback_status"] = self.state.playback_status
            if self.state.playback_status != "Playing" and any(
                b != self._active_bus_name and info.get("playback_status") == "Playing"
                for b, info in self._players.items()
            ):
                asyncio.create_task(self._select_best_player())
        asyncio.create_task(self._emit_state())

    def _apply_mpris_props(
        self, bus_name: str, root_props: dict[str, Any], player_props: dict[str, Any]
    ) -> None:
        identity = str(
            root_props.get("Identity")
            or self._players.get(bus_name, {}).get("identity", "")
        )
        self.state.player_bus_name = bus_name
        self.state.player_name = friendly_player_name(bus_name, identity)

        if "PlaybackStatus" in player_props:
            self.state.playback_status = str(player_props["PlaybackStatus"])
        if "Position" in player_props:
            self.state.position_us = max(0, int(player_props["Position"]))
        if "Volume" in player_props:
            self.state.volume = max(0.0, min(1.0, float(player_props["Volume"])))
        if "Shuffle" in player_props:
            self.state.shuffle = bool(player_props["Shuffle"])
        if "LoopStatus" in player_props:
            self.state.loop_status = str(player_props["LoopStatus"])
        for prop_key, attr in (
            ("CanGoNext", "can_go_next"),
            ("CanGoPrevious", "can_go_previous"),
            ("CanPlay", "can_play"),
            ("CanPause", "can_pause"),
            ("CanSeek", "can_seek"),
        ):
            if prop_key in player_props:
                setattr(self.state, attr, bool(player_props[prop_key]))

        if "Metadata" in player_props and isinstance(player_props["Metadata"], dict):
            meta = player_props["Metadata"]
            self.state.title = str(meta.get("xesam:title") or "")
            artists = meta.get("xesam:artist") or []
            if isinstance(artists, (list, tuple)):
                self.state.artist = ", ".join(str(a) for a in artists if a)
            else:
                self.state.artist = str(artists)
            self.state.album = str(meta.get("xesam:album") or "")
            self.state.track_id = str(meta.get("mpris:trackid") or "")
            self.state.track_url = str(meta.get("xesam:url") or "")
            self.state.length_us = max(0, int(meta.get("mpris:length") or 0))
            new_art = str(meta.get("mpris:artUrl") or "")
            if new_art != self.state.art_url:
                self.state.art_url = new_art
                self._schedule_art_cache(new_art)
            self.state.youtube_video_id = extract_youtube_video_id(
                self.state.track_url,
                self.state.art_url,
                self.state.track_id,
            )

        self.state.updated_at = time.monotonic()

    def _schedule_art_cache(self, art_url: str) -> None:
        if not art_url:
            self.state.art_local_path = ""
            return
        if art_url.startswith("file://"):
            self.state.art_local_path = art_url
            return
        if art_url.startswith(("http://", "https://")):
            if self._art_task is not None and not self._art_task.done():
                self._art_task.cancel()
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            self._art_task = loop.create_task(self._download_art(art_url))
        else:
            self.state.art_local_path = art_url

    async def _download_art(self, art_url: str) -> None:
        try:
            self._art_cache_dir.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(art_url.encode("utf-8")).hexdigest()[:24]
            target = self._art_cache_dir / f"{digest}.img"
            if not target.exists():
                timeout = aiohttp.ClientTimeout(total=6.0)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get(art_url) as resp:
                        if resp.status != 200:
                            return
                        data = await resp.read()
                target.write_bytes(data)
            if self.state.art_url == art_url:
                self.state.art_local_path = target.as_uri()
                await self._emit_state()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("Album art download failed for %s", art_url, exc_info=True)

    async def _position_poll_loop(self) -> None:
        tick = 0
        while self._running:
            try:
                await asyncio.sleep(0.5)
                tick += 1
                if self._active_props_iface is None:
                    continue

                changed = False
                if self.state.playback_status == "Playing":
                    pos = _unwrap(
                        await self._active_props_iface.call_get(MPRIS_PLAYER_IFACE, "Position")
                    )
                    self.state.position_us = max(0, int(pos))
                    changed = True

                # Poll Metadata / PlaybackStatus / Volume every ~1.0 s as a fallback in case a player
                # (e.g. Chromium) drops or batches PropertiesChanged signals on Media-Next skips
                if tick % 2 == 0 and self._active_bus_name:
                    try:
                        all_props = _unwrap(
                            await self._active_props_iface.call_get_all(MPRIS_PLAYER_IFACE)
                        )
                        if isinstance(all_props, dict):
                            # MPRIS2 spec: Position is only guaranteed fresh via Get("Position"),
                            # NOT GetAll (Chromium/Helium often returns stale/0 Position in GetAll,
                            # which caused a 1-second jump/flicker when synced to storyboards).
                            if self.state.playback_status == "Playing" and "Position" in all_props:
                                all_props = {k: v for k, v in all_props.items() if k != "Position"}
                            prev_sig = (
                                self.state.playback_status,
                                self.state.title,
                                self.state.artist,
                                self.state.album,
                                self.state.art_url,
                                self.state.track_id,
                                self.state.length_us,
                                round(self.state.volume, 3),
                            )
                            self._apply_mpris_props(self._active_bus_name, {}, all_props)
                            new_sig = (
                                self.state.playback_status,
                                self.state.title,
                                self.state.artist,
                                self.state.album,
                                self.state.art_url,
                                self.state.track_id,
                                self.state.length_us,
                                round(self.state.volume, 3),
                            )
                            if new_sig != prev_sig:
                                if self._active_bus_name in self._players:
                                    self._players[self._active_bus_name]["playback_status"] = (
                                        self.state.playback_status
                                    )
                                changed = True
                    except Exception:
                        pass

                if changed:
                    self.state.updated_at = time.monotonic()
                    await self._emit_state()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.debug("Position/volume poll error", exc_info=True)

    async def _emit_state(self) -> None:
        if self._on_state_changed is None:
            return
        res = self._on_state_changed(self.state)
        if asyncio.iscoroutine(res):
            await res

    # ------------------------------------------------------------------
    # Transport & Volume Controls (safe no-op when headless/no player)
    # ------------------------------------------------------------------

    async def play_pause(self) -> bool:
        if self._active_player_iface is None:
            return False
        await self._active_player_iface.call_play_pause()
        return True

    async def play(self) -> bool:
        if self._active_player_iface is None:
            return False
        await self._active_player_iface.call_play()
        return True

    async def pause(self) -> bool:
        if self._active_player_iface is None:
            return False
        await self._active_player_iface.call_pause()
        return True

    async def next_track(self) -> bool:
        if self._active_player_iface is None:
            return False
        await self._active_player_iface.call_next()
        return True

    async def previous_track(self) -> bool:
        if self._active_player_iface is None:
            return False
        await self._active_player_iface.call_previous()
        return True

    async def seek(self, offset_us: int) -> bool:
        if self._active_player_iface is None:
            return False
        await self._active_player_iface.call_seek(int(offset_us))
        return True

    async def set_position(self, position_us: int) -> bool:
        pos = max(0, int(position_us))
        if self._active_player_iface is None:
            return False
        if self.state.track_id:
            try:
                await self._active_player_iface.call_set_position(self.state.track_id, pos)
                self.state.position_us = pos
                await self._emit_state()
                return True
            except Exception:
                pass
        delta = pos - self.state.position_us
        await self._active_player_iface.call_seek(delta)
        self.state.position_us = pos
        await self._emit_state()
        return True

    async def set_volume(self, volume: float) -> bool:
        clamped = max(0.0, min(1.0, float(volume)))
        self.state.volume = clamped
        if self._active_props_iface is None:
            return False
        try:
            from dbus_next import Variant

            await self._active_props_iface.call_set(
                MPRIS_PLAYER_IFACE, "Volume", Variant("d", clamped)
            )
            return True
        except Exception:
            logger.debug("Failed setting MPRIS volume", exc_info=True)
            return False

    async def set_shuffle(self, enabled: bool) -> bool:
        self.state.shuffle = bool(enabled)
        self.state.updated_at = time.monotonic()
        if self._active_props_iface is None:
            await self._emit_state()
            return False
        try:
            from dbus_next import Variant

            await self._active_props_iface.call_set(
                MPRIS_PLAYER_IFACE, "Shuffle", Variant("b", bool(enabled))
            )
            await self._emit_state()
            return True
        except Exception as exc:
            logger.debug(
                "Player %s rejected/ignored MPRIS Shuffle=%s (%s); keeping optimistic state",
                self._active_bus_name,
                enabled,
                exc,
            )
            await self._emit_state()
            return False

    async def set_loop_status(self, status: str) -> bool:
        if status not in LOOP_STATUS_ORDER:
            return False
        self.state.loop_status = status
        self.state.updated_at = time.monotonic()
        if self._active_props_iface is None:
            await self._emit_state()
            return False
        try:
            from dbus_next import Variant

            await self._active_props_iface.call_set(
                MPRIS_PLAYER_IFACE, "LoopStatus", Variant("s", status)
            )
            await self._emit_state()
            return True
        except Exception as exc:
            logger.debug(
                "Player %s rejected/ignored MPRIS LoopStatus=%s (%s); keeping optimistic state",
                self._active_bus_name,
                status,
                exc,
            )
            await self._emit_state()
            return False

    async def cycle_loop_status(self) -> str:
        """Cycle LoopStatus through None -> Playlist -> Track and persist optimistically."""
        curr = self.state.loop_status
        nxt = (
            LOOP_STATUS_ORDER[(LOOP_STATUS_ORDER.index(curr) + 1) % len(LOOP_STATUS_ORDER)]
            if curr in LOOP_STATUS_ORDER
            else "None"
        )
        await self.set_loop_status(nxt)
        return nxt
