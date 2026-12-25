#!/usr/bin/env python3
"""Smart Desktop Widget System — Unified Entry Point.

Boots CoreDaemon + Qt 6 QML Shell inside a unified asyncio/Qt event loop.
Binds widgets to the target 2K monitor (prefers BOE / HDMI 2560x1440), provides
invisible edge mouse-hotspots & global keyboard shortcuts for on-demand summoning,
and hosts Settings Hub (09) as a regular movable desktop window.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from pathlib import Path
from typing import Any

# Ensure src/ is importable when invoked as `python3 src/main.py`
SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from core.daemon.daemon import CoreDaemon
from core.daemon.plugin_api import AnchorZone
from core.paths import AppPaths

logger = logging.getLogger("smart_widgets.main")

EDGE_ZONES: tuple[AnchorZone, ...] = (
    "top_left",
    "top_center",
    "top_right",
    "left_center",
    "center",
    "right_center",
    "bottom_left",
    "bottom_center",
    "bottom_right",
)


def _configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def _apply_disable_ai_override(daemon: CoreDaemon) -> None:
    """Force integrated AI features off for the current session without modifying config.json."""
    ai_cfg = daemon.config.get("ai_companion")
    if not isinstance(ai_cfg, dict):
        ai_cfg = {}
        daemon.config["ai_companion"] = ai_cfg
    ai_cfg["enabled"] = False
    en_cfg = daemon.config.get("enabled_widgets")
    if not isinstance(en_cfg, dict):
        en_cfg = {}
        daemon.config["enabled_widgets"] = en_cfg
    en_cfg["07_ai_assistant"] = False


async def _run_headless_daemon(daemon: CoreDaemon, *, disable_ai: bool = False) -> int:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    if disable_ai:
        _apply_disable_ai_override(daemon)
    daemon.discover_plugins()
    await daemon.start()
    logger.info(
        "CoreDaemon running headless (%d plugins discovered). Press Ctrl+C to stop.",
        len(daemon.plugins),
    )
    try:
        await stop_event.wait()
    finally:
        await daemon.stop()
    return 0


def _run_qt_shell(
    open_settings_on_boot: bool = False,
    open_setup_on_boot: bool = False,
    disable_ai: bool = False,
) -> int:
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QGuiApplication, QIcon

    try:
        from PySide6.QtWidgets import QApplication

        app: QGuiApplication = QApplication(sys.argv)
    except ImportError:
        app = QGuiApplication(sys.argv)

    # Keep applicationName("smart-widgets") for backward-compatible XDG paths & KWallet,
    # while presenting the full Shapeless brand & SVG logo to KDE Plasma / taskbar / tray.
    app.setApplicationName("smart-widgets")
    app.setDesktopFileName("smart-widgets")
    app.setApplicationDisplayName("Shapeless")
    app.setOrganizationName("Shapeless")
    logo_path = AppPaths.BRANDING_DIR / "shapeless_logo.svg"
    if logo_path.is_file():
        app.setWindowIcon(QIcon(str(logo_path)))
    app.setQuitOnLastWindowClosed(False)

    daemon = CoreDaemon()
    if disable_ai:
        _apply_disable_ai_override(daemon)

    from core.daemon.kwin_glass_client import KWinGlassClient
    from core.ui.EdgeHotspotWindow import EdgeHotspotWindow
    from core.ui.LayerShellWindow import LayerShellWindow, resolve_target_screen

    kwin_glass = KWinGlassClient(app)
    kwin_glass.refresh_availability(try_autoload=True)
    daemon._compositor_transparency_provider = kwin_glass.get_window_transparency_map

    preferred_monitor = str(
        daemon.config.get("appearance", {}).get("target_monitor", "")
        if isinstance(daemon.config.get("appearance"), dict)
        else ""
    )
    target_screen = resolve_target_screen(preferred_monitor or None)
    if target_screen is not None:
        g = target_screen.geometry()
        logger.info(
            "Target monitor selected: name=%s mfg=%s model=%s geom=%dx%d+%d+%d",
            target_screen.name(),
            target_screen.manufacturer(),
            target_screen.model(),
            g.width(),
            g.height(),
            g.x(),
            g.y(),
        )
        if g.width() > 0 and g.height() > 0:
            daemon.wallpaper_provider._screen_size = (g.width(), g.height())
            daemon.wallpaper_provider.reload()

    try:
        import qasync  # type: ignore[import-not-found]

        loop = qasync.QEventLoop(app)
        asyncio.set_event_loop(loop)
    except ImportError:
        logger.warning("qasync not installed; falling back to headless asyncio daemon mode.")
        return asyncio.run(_run_headless_daemon(daemon))

    windows: dict[str, LayerShellWindow] = {}
    music_fs_win: LayerShellWindow | None = None
    music_fs_was_pinned: bool = False
    music_peek_active: bool = False
    music_peek_restore_expanded: bool = False
    music_peek_restore_timer: QTimer | None = None
    hotspots: dict[tuple[str, str, str], EdgeHotspotWindow] = {}
    hide_timers: dict[str, QTimer] = {}
    pinned_widgets: set[str] = set()
    cluster_morph_seq: dict[str, int] = {}
    cluster_morphing_out: dict[str, str] = {}
    enabled_widgets: dict[str, bool] = {
        str(k): bool(v)
        for k, v in (
            daemon.config.get("enabled_widgets", {})
            if isinstance(daemon.config.get("enabled_widgets"), dict)
            else {}
        ).items()
    }
    widget_anchors: dict[str, str] = {
        str(k): str(v)
        for k, v in (
            daemon.config.get("widget_anchors", {})
            if isinstance(daemon.config.get("widget_anchors"), dict)
            else {}
        ).items()
    }
    widget_screens: dict[str, str] = {
        str(k): str(v or "")
        for k, v in (
            daemon.config.get("widget_screens", {})
            if isinstance(daemon.config.get("widget_screens"), dict)
            else {}
        ).items()
    }
    zone_groups: dict[str, bool] = {
        str(k): bool(v)
        for k, v in (
            daemon.config.get("zone_groups", {})
            if isinstance(daemon.config.get("zone_groups"), dict)
            else {}
        ).items()
    }
    spot_active_widget: dict[str, str] = {}
    screen_fullscreen_map: dict[str, bool] = {}

    from widgets.w09_settings_hub.config_store import (
        WIDGET_LABELS,
        WIDGET_METADATA,
        is_ai_features_enabled,
        spot_key,
    )

    ai_features_enabled: bool = is_ai_features_enabled(daemon.config)
    _WIDGET_ORDER: tuple[str, ...] = tuple(WIDGET_LABELS.keys())

    def _is_widget_enabled(wid: str) -> bool:
        if wid == "09_settings_hub":
            return True
        if wid == "07_ai_assistant" and not ai_features_enabled:
            return False
        return bool(enabled_widgets.get(wid, True))

    def _effective_anchor(wid: str) -> str:
        if wid == "09_settings_hub":
            return "center_overlay"
        configured = widget_anchors.get(wid, "")
        if configured in EDGE_ZONES:
            return configured
        plugin = daemon.plugins.get(wid)
        return str(plugin.anchor) if plugin is not None else "top_left"

    def _effective_screen_key(wid: str) -> str:
        if wid == "09_settings_hub":
            return ""
        raw = str(widget_screens.get(wid, "") or "").strip()
        if raw.lower() in ("primary", "main", "default"):
            return ""
        return raw

    def _resolve_screen_by_key(screen_key: str) -> Any:
        sk = str(screen_key or "").strip()
        if not sk:
            return target_screen or resolve_target_screen()
        for scr in QGuiApplication.screens():
            if str(scr.name() or "").strip() == sk:
                return scr
        return target_screen or resolve_target_screen()

    def _effective_spot(wid: str) -> tuple[str, str]:
        return (_effective_screen_key(wid), _effective_anchor(wid))

    def _is_spot_grouped(screen_key: str, zone: str) -> bool:
        key = spot_key(screen_key, zone)
        if key in zone_groups:
            return bool(zone_groups[key])
        return True

    def _widgets_in_spot(
        screen_key: str, zone: str, *, enabled_only: bool = False
    ) -> list[str]:
        ordered_ids = list(dict.fromkeys([*_WIDGET_ORDER, *daemon.plugins.keys()]))
        out: list[str] = []
        for wid in ordered_ids:
            if wid == "09_settings_hub" or wid not in daemon.plugins:
                continue
            if _effective_screen_key(wid) != screen_key or _effective_anchor(wid) != zone:
                continue
            if enabled_only and not _is_widget_enabled(wid):
                continue
            out.append(wid)
        return out

    def _effective_slot_group(wid: str) -> str | None:
        if wid == "09_settings_hub":
            return None
        sk, zone = _effective_spot(wid)
        if not _is_spot_grouped(sk, zone):
            return None
        members = _widgets_in_spot(sk, zone, enabled_only=True)
        if len(members) > 1:
            return f"spot_cluster:{spot_key(sk, zone)}"
        return None

    def _spot_members_for_group(group: str) -> list[str]:
        if not group.startswith("spot_cluster:"):
            return []
        sk_zone = group[len("spot_cluster:"):]
        if ":" not in sk_zone:
            return []
        sk, zone = sk_zone.rsplit(":", 1)
        return _widgets_in_spot(sk, zone, enabled_only=True)

    def _sync_disabled_slots() -> None:
        disabled_tl = {
            s
            for s in daemon.slot_mutex.slots
            if (not _is_widget_enabled(s))
            or (_effective_anchor(s) != "top_left")
            or (_effective_screen_key(s) != "")
        }
        daemon.slot_mutex.set_disabled_slots(disabled_tl)

    def _sync_all_cluster_pagers() -> None:
        """Push live dynamic N-dot pager slots to every widget window."""
        badges = getattr(daemon.slot_mutex, "_badges", {})
        tl_active = daemon.slot_mutex.active_slot_id
        for wid, win in windows.items():
            if wid == "09_settings_hub" or not hasattr(win, "set_cluster_slots"):
                continue
            sk, zone = _effective_spot(wid)
            members = _widgets_in_spot(sk, zone, enabled_only=True)
            if not _is_spot_grouped(sk, zone) or len(members) <= 1:
                win.set_cluster_slots([], managed=True)
                continue
            skey = spot_key(sk, zone)
            active_id = spot_active_widget.get(skey, "")
            if active_id not in members:
                if sk == "" and zone == "top_left" and tl_active in members:
                    active_id = tl_active
                else:
                    active_id = members[0]
                spot_active_widget[skey] = active_id
            slot_payload: list[dict[str, Any]] = []
            for m_id in members:
                b = badges.get(m_id)
                b_count = int(b.count) if b is not None else 0
                b_urgent = bool(b.urgent) if b is not None else False
                meta = WIDGET_METADATA.get(m_id, {})
                m_plugin = daemon.plugins.get(m_id)
                disp = str(
                    meta.get("name")
                    or (m_plugin.display_name if m_plugin is not None else WIDGET_LABELS.get(m_id, m_id))
                )
                slot_payload.append(
                    {
                        "widget_id": m_id,
                        "display_name": disp,
                        "active": m_id == active_id,
                        "badge_count": b_count,
                        "has_pulse": (m_id != active_id) and (b_count > 0),
                        "urgent": b_urgent,
                    }
                )
            win.set_cluster_slots(slot_payload, managed=True)

    def _sync_ungrouped_offsets() -> None:
        """Tile co-located ungrouped widgets side-by-side / stacked with 16px gaps."""
        spots: dict[tuple[str, str], list[str]] = {}
        for wid in windows:
            if wid == "09_settings_hub":
                continue
            spot = _effective_spot(wid)
            spots.setdefault(spot, []).append(wid)

        gap = 16
        for (sk, zone), _raw_ids in spots.items():
            members = _widgets_in_spot(sk, zone, enabled_only=True)
            all_spot = _widgets_in_spot(sk, zone, enabled_only=False)
            grouped = _is_spot_grouped(sk, zone)
            if grouped or len(members) <= 1:
                for m_id in all_spot:
                    w = windows.get(m_id)
                    if w is not None and hasattr(w, "set_layout_offset"):
                        w.set_layout_offset(0, 0)
                continue

            scr = _resolve_screen_by_key(sk)
            sw = int(scr.geometry().width()) if scr is not None else 2560
            max_span_x = max(600, sw - 64)

            if zone in ("top_left", "top_right", "bottom_left", "bottom_right"):
                cur_x = 0
                cur_y = 0
                row_max_h = 0
                for m_id in members:
                    plugin = daemon.plugins.get(m_id)
                    pw, ph = plugin.expanded_size if plugin is not None else (480, 280)
                    if cur_x > 0 and (cur_x + pw) > max_span_x:
                        cur_x = 0
                        cur_y += row_max_h + gap
                        row_max_h = 0
                    w = windows.get(m_id)
                    if w is not None and hasattr(w, "set_layout_offset"):
                        w.set_layout_offset(cur_x, cur_y)
                    cur_x += pw + gap
                    row_max_h = max(row_max_h, ph)
            elif zone in ("top_center", "bottom_center", "left_center", "right_center"):
                cur_y = 0
                for m_id in members:
                    plugin = daemon.plugins.get(m_id)
                    _pw, ph = plugin.expanded_size if plugin is not None else (480, 280)
                    w = windows.get(m_id)
                    if w is not None and hasattr(w, "set_layout_offset"):
                        w.set_layout_offset(0, cur_y)
                    cur_y += ph + gap
            else:  # center -> side-by-side centered around horizontal midpoint
                widths = [
                    (daemon.plugins[m_id].expanded_size[0] if m_id in daemon.plugins else 480)
                    for m_id in members
                ]
                total_w = sum(widths) + gap * max(0, len(widths) - 1)
                cursor_x = -total_w // 2
                for m_id, pw in zip(members, widths):
                    dx = cursor_x + pw // 2
                    w = windows.get(m_id)
                    if w is not None and hasattr(w, "set_layout_offset"):
                        w.set_layout_offset(dx, 0)
                    cursor_x += pw + gap

            for m_id in all_spot:
                if m_id not in members:
                    w = windows.get(m_id)
                    if w is not None and hasattr(w, "set_layout_offset"):
                        w.set_layout_offset(0, 0)

    _sync_disabled_slots()
    init_spatial = (
        daemon.config.get("spatial_rules")
        if isinstance(daemon.config.get("spatial_rules"), dict)
        else {}
    )
    always_visible = bool(init_spatial.get("always_visible_on_desktop", False))
    init_app_section = (
        daemon.config.get("appearance")
        if isinstance(daemon.config.get("appearance"), dict)
        else {}
    )
    glass_render_mode: str = (
        str(init_app_section.get("glass_render_mode", "dynamic")).strip().lower()
        if str(init_app_section.get("glass_render_mode", "dynamic")).strip().lower()
        in ("dynamic", "prerendered")
        else "dynamic"
    )
    settings_live_global_rect: Any = None
    settings_last_move_ts: float = 0.0
    settings_pan_screen: str = ""
    settings_pan_geom: Any = None
    settings_drag_vx: float = 0.0
    settings_drag_vy: float = 0.0
    settings_drag_prev_x: float = 0.0
    settings_drag_prev_y: float = 0.0
    settings_drag_prev_t: float = 0.0
    kwin_first_update_logged: bool = False
    composite_busy: bool = False
    composite_pending: bool = False
    composite_pending_drag_only: bool = True
    capture_producer_task: asyncio.Task[None] | None = None
    capture_wakeup_event: asyncio.Event | None = None
    drag_settle_timer = QTimer()
    drag_settle_timer.setSingleShot(True)
    drag_settle_timer.setInterval(20)
    drag_end_timer = QTimer()
    drag_end_timer.setSingleShot(True)
    drag_end_timer.setInterval(150)
    fullscreen_active = bool(getattr(daemon, "_fullscreen_active", False))
    hotspot_settings: dict[str, Any] = {
        "hotspot_dwell_ms": int(init_spatial.get("hotspot_dwell_ms", 140)),
        "hotspot_max_speed_px_s": int(init_spatial.get("hotspot_max_speed_px_s", 280)),
        "hotspot_fade_out_delay_ms": int(init_spatial.get("hotspot_fade_out_delay_ms", 650)),
        "disable_hotspots_in_fullscreen": bool(
            init_spatial.get("disable_hotspots_in_fullscreen", True)
        ),
        "allow_widgets_over_fullscreen": bool(
            init_spatial.get("allow_widgets_over_fullscreen", True)
        ),
        "fullscreen_gaming_hide": bool(init_spatial.get("fullscreen_gaming_hide", True)),
    }

    def _is_screen_fullscreen(screen_key: str) -> bool:
        if screen_key in screen_fullscreen_map:
            return bool(screen_fullscreen_map[screen_key])
        return bool(fullscreen_active) if screen_key == "" else False

    def _ensure_hotspot(screen_key: str, zone: AnchorZone, mode: str) -> EdgeHotspotWindow:
        key = (screen_key, str(zone), mode)
        hs = hotspots.get(key)
        if hs is not None:
            return hs
        scr = _resolve_screen_by_key(screen_key)
        hs = EdgeHotspotWindow(zone=zone, mode=mode, target_screen=scr)
        hs.hotspotEntered.connect(
            lambda z, m, sk=screen_key: _on_hotspot_entered(sk, z, m)
        )
        hs.show()
        hotspots[key] = hs
        return hs

    def _sync_hotspot_settings() -> None:
        dwell_ms = int(hotspot_settings["hotspot_dwell_ms"])
        max_speed = int(hotspot_settings["hotspot_max_speed_px_s"])

        # Collect every (screen_key, zone) that hosts at least one enabled widget
        active_spots: set[tuple[str, str]] = set()
        for wid in daemon.plugins:
            if wid == "09_settings_hub" or not _is_widget_enabled(wid):
                continue
            sk, z = _effective_spot(wid)
            if z in EDGE_ZONES:
                active_spots.add((sk, z))
                _ensure_hotspot(sk, z, "desktop_area")  # type: ignore[arg-type]
                _ensure_hotspot(sk, z, "edge_strip")  # type: ignore[arg-type]

        for (sk, z, _mode), hs in list(hotspots.items()):
            hs.apply_settings(dwell_ms=dwell_ms, max_speed_px_s=max_speed)
            suppress_scr = bool(
                _is_screen_fullscreen(sk) and hotspot_settings["disable_hotspots_in_fullscreen"]
            )
            hs.set_suppressed(suppress_scr or ((sk, z) not in active_spots))

    def _cancel_hide(wid: str) -> None:
        timer = hide_timers.get(wid)
        if timer is not None and timer.isActive():
            timer.stop()

    def _schedule_hide(wid: str, delay_ms: int | None = None) -> None:
        if always_visible or wid in pinned_widgets or wid == "09_settings_hub":
            return
        effective_delay = (
            int(delay_ms)
            if delay_ms is not None
            else int(hotspot_settings["hotspot_fade_out_delay_ms"])
        )
        timer = hide_timers.get(wid)
        if timer is None:
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(lambda w=wid: _hide_if_unpinned(w))
            hide_timers[wid] = timer
        timer.start(max(100, effective_delay))

    def _restore_music_after_peek() -> None:
        nonlocal music_peek_active, music_peek_restore_expanded
        win = windows.get("06_music_player")
        svc = daemon.services.get("06_music_player")
        if win is not None and win.isVisible() and not getattr(win, "_hiding_after_fade", False):
            # User hovered or re-summoned the widget before it finished hiding
            return
        should_expand = music_peek_restore_expanded
        music_peek_active = False
        music_peek_restore_expanded = False
        if win is not None and hasattr(win, "setFullscreenPassthrough"):
            win.setFullscreenPassthrough(False)
        if should_expand and svc is not None and getattr(svc, "is_compact", False):
            try:
                asyncio.ensure_future(
                    svc.apply_layout_mode("expanded", reason="track_change_peek_end")
                )
            except RuntimeError:
                pass

    def _hide_if_unpinned(wid: str) -> None:
        nonlocal music_peek_restore_timer
        win = windows.get(wid)
        if win is None or always_visible or wid in pinned_widgets or win._is_hovered:
            return
        win.fade_out()
        if wid == "06_music_player" and music_peek_active:
            if music_peek_restore_timer is None:
                music_peek_restore_timer = QTimer()
                music_peek_restore_timer.setSingleShot(True)
                music_peek_restore_timer.timeout.connect(_restore_music_after_peek)
            music_peek_restore_timer.start(380)

    def _screen_geom() -> Any:
        scr = target_screen or resolve_target_screen()
        return scr.geometry() if scr is not None else None

    def _screen_for_rect(rect: Any) -> Any:
        if rect is not None and not rect.isEmpty():
            center = rect.center()
            for scr in QGuiApplication.screens():
                if scr.geometry().contains(center):
                    return scr
        return target_screen or resolve_target_screen()

    def _screen_geom_for_rect(rect: Any) -> Any:
        scr = _screen_for_rect(rect)
        return scr.geometry() if scr is not None else None

    def _apply_settings_uv_pan(rect: Any, *, lead_scale: float = 1.0) -> bool:
        """Synchronously pan Settings Hub's GPU UV rect across the cached monitor texture.

        Zero CPU compositing, zero QImage allocations, zero texture uploads (0.03 ms CPU +
        0.35 ms GPU). Applies a clamped 1-frame velocity lead during active drag to cancel
        Wayland's 1-frame compositor move delay.
        """
        nonlocal settings_pan_screen, settings_pan_geom
        win = windows.get("09_settings_hub")
        if win is None or not win.isVisible() or glass_render_mode != "dynamic":
            return False
        scr = _screen_for_rect(rect)
        if scr is None:
            return False
        scr_name = scr.name()
        if settings_pan_screen != scr_name or settings_pan_geom is None:
            pan_geom = daemon.wallpaper_provider.activate_screen_backdrop("09_settings_hub", scr_name)
            if pan_geom is None or pan_geom.isEmpty():
                # Monitor backdrop not cached yet; wake producer to grab it immediately
                if capture_wakeup_event is not None:
                    capture_wakeup_event.set()
                return False
            settings_pan_screen = scr_name
            settings_pan_geom = pan_geom
            if hasattr(win, "bump_backdrop_revision"):
                win.bump_backdrop_revision(live=True)

        pg = settings_pan_geom
        sw = max(1.0, float(pg.width()))
        sh = max(1.0, float(pg.height()))
        hz = max(30.0, min(240.0, float(scr.refreshRate()) if scr.refreshRate() >= 30.0 else 60.0))
        # ~1.15 display frames of lead cancels Wayland's 1-frame move presentation lag
        lead_s = (1.15 / hz) * max(0.0, float(lead_scale))
        pred_dx = max(-60.0, min(60.0, settings_drag_vx * lead_s))
        pred_dy = max(-60.0, min(60.0, settings_drag_vy * lead_s))
        u0 = (float(rect.x()) + pred_dx - float(pg.x())) / sw
        v0 = (float(rect.y()) + pred_dy - float(pg.y())) / sh
        uw = float(rect.width()) / sw
        vh = float(rect.height()) / sh
        if hasattr(win, "set_backdrop_uv_rect"):
            win.set_backdrop_uv_rect(u0, v0, uw, vh)
        return True

    def _on_drag_settle() -> None:
        """Snap predicted UV offset cleanly to exact (x, y) the instant pointer stops moving."""
        nonlocal settings_drag_vx, settings_drag_vy
        settings_drag_vx = 0.0
        settings_drag_vy = 0.0
        if settings_pan_screen and settings_live_global_rect is not None:
            _apply_settings_uv_pan(settings_live_global_rect, lead_scale=0.0)

    def _on_drag_end() -> None:
        """Exit GPU UV-pan mode after drag finishes and resume live 72 FPS CaptureArea."""
        nonlocal settings_pan_screen, settings_pan_geom, settings_drag_vx, settings_drag_vy
        settings_drag_vx = 0.0
        settings_drag_vy = 0.0
        settings_pan_screen = ""
        settings_pan_geom = None
        if capture_wakeup_event is not None:
            capture_wakeup_event.set()

    drag_settle_timer.timeout.connect(_on_drag_settle)
    drag_end_timer.timeout.connect(_on_drag_end)

    def _is_compositor_glass_active() -> bool:
        return bool(kwin_glass.available and glass_render_mode == "dynamic")

    def _sync_compositor_glass_state() -> None:
        active = _is_compositor_glass_active()
        for win in windows.values():
            if hasattr(win, "set_compositor_glass_enabled"):
                win.set_compositor_glass_enabled(active)
        if not active and kwin_glass.available:
            kwin_glass.clear_all()
        settings_svc = daemon.services.get("09_settings_hub")
        if settings_svc is not None and hasattr(settings_svc, "set_kwin_glass_status"):
            settings_svc.set_kwin_glass_status(active, kwin_glass.plugin_version)
        _sync_dynamic_timer()

    kwin_glass.availabilityChanged.connect(lambda _avail: _sync_compositor_glass_state())
    kwin_glass.pluginReloaded.connect(_sync_compositor_glass_state)

    def _on_settings_rect_fast(sr: dict[str, Any]) -> None:
        """0-hop synchronous D-Bus fast path: pans GPU UV rect in 0.03 ms on every move step."""
        nonlocal settings_live_global_rect, settings_last_move_ts
        nonlocal settings_drag_vx, settings_drag_vy, settings_drag_prev_x, settings_drag_prev_y, settings_drag_prev_t
        import time as _time
        from PySide6.QtCore import QRect

        if not all(k in sr for k in ("x", "y", "w", "h")):
            return
        w, h = int(sr["w"]), int(sr["h"])
        if w <= 0 or h <= 0:
            return
        x, y = int(sr["x"]), int(sr["y"])
        new_rect = QRect(x, y, w, h)
        if settings_live_global_rect == new_rect:
            return

        now = _time.monotonic()
        if _is_compositor_glass_active():
            settings_live_global_rect = new_rect
            settings_last_move_ts = now
            return
        dt = now - settings_drag_prev_t
        if settings_drag_prev_t > 0.0 and 0.001 <= dt <= 0.045:
            inst_vx = (float(x) - settings_drag_prev_x) / dt
            inst_vy = (float(y) - settings_drag_prev_y) / dt
            # Zero velocity immediately on sharp direction reversal so there is never overshoot
            if settings_drag_vx * inst_vx < 0.0:
                settings_drag_vx = inst_vx * 0.4
            else:
                settings_drag_vx = 0.45 * settings_drag_vx + 0.55 * inst_vx
            if settings_drag_vy * inst_vy < 0.0:
                settings_drag_vy = inst_vy * 0.4
            else:
                settings_drag_vy = 0.45 * settings_drag_vy + 0.55 * inst_vy
        else:
            settings_drag_vx = 0.0
            settings_drag_vy = 0.0

        settings_drag_prev_x = float(x)
        settings_drag_prev_y = float(y)
        settings_drag_prev_t = now
        settings_live_global_rect = new_rect
        settings_last_move_ts = now

        if _apply_settings_uv_pan(new_rect, lead_scale=1.0):
            drag_settle_timer.start()
            drag_end_timer.start()

    def _effective_global_rect(wid: str, win: LayerShellWindow) -> Any:
        if wid == "09_settings_hub" and settings_live_global_rect is not None:
            return settings_live_global_rect
        return win.global_padded_rect()

    def _any_visible_windows() -> bool:
        return any(
            w.isVisible() and not getattr(w, "_hiding_after_fade", False)
            for w in windows.values()
        )

    def _visible_widget_items() -> list[tuple[str, LayerShellWindow]]:
        return [
            (wid, win)
            for wid, win in windows.items()
            if win.isVisible() and not getattr(win, "_hiding_after_fade", False)
        ]

    async def _composite_visible_widgets_async(*, drag_only: bool = False) -> None:
        """Fast off-thread consumer: composites from cached captures in ~1.5 ms (zero D-Bus wait)."""
        nonlocal composite_busy, composite_pending, composite_pending_drag_only
        if composite_busy:
            composite_pending = True
            if not drag_only:
                composite_pending_drag_only = False
            return
        if glass_render_mode != "dynamic":
            return
        composite_busy = True
        cur_drag_only = drag_only
        try:
            while True:
                composite_pending = False
                composite_pending_drag_only = True
                if glass_render_mode != "dynamic":
                    break
                if cur_drag_only:
                    sh_win = windows.get("09_settings_hub")
                    visible_items = (
                        [("09_settings_hub", sh_win)]
                        if sh_win is not None
                        and sh_win.isVisible()
                        and not getattr(sh_win, "_hiding_after_fade", False)
                        else []
                    )
                else:
                    visible_items = _visible_widget_items()
                if not visible_items:
                    break
                underlying = list(getattr(daemon, "_window_entries", []) or [])
                desktops = list(getattr(daemon, "_desktop_entries", []) or [])
                for wid, win in visible_items:
                    if not win.isVisible() or getattr(win, "_hiding_after_fade", False):
                        continue
                    rect = _effective_global_rect(wid, win)
                    scr_geom = _screen_geom_for_rect(rect)
                    # Composite at 0.5x when Dual-Kawase blur is active (4x smaller GPU upload on iGPU);
                    # use 1.0x crisp full-res when user sets bg_blur to 0%.
                    win_blur = float(
                        win._get_bg_blur()
                        if hasattr(win, "_get_bg_blur")
                        else getattr(win, "_appearance", {}).get("bgBlur", 0.12)
                    )
                    comp_scale = 0.5 if win_blur > 0.008 else 1.0
                    ok = await daemon.wallpaper_provider.composite_from_cache(
                        wid,
                        rect,
                        underlying,
                        scr_geom,
                        desktop_entries=desktops,
                        scale_factor=comp_scale,
                    )
                    if ok and hasattr(win, "bump_backdrop_revision"):
                        win.bump_backdrop_revision(live=True)
                if not composite_pending:
                    break
                cur_drag_only = composite_pending_drag_only
        except Exception:
            logger.warning("Dynamic backdrop composite failed", exc_info=True)
        finally:
            composite_busy = False

    def _schedule_composite(*, drag_only: bool = False) -> None:
        if glass_render_mode != "dynamic" or not _any_visible_windows():
            return
        try:
            asyncio.ensure_future(_composite_visible_widgets_async(drag_only=drag_only))
        except RuntimeError:
            pass

    def _select_vsync_period_s(capture_ema_s: float) -> float:
        """Pick the tightest clean integer divisor of the display refresh rate for judder-free pacing."""
        scr = target_screen or resolve_target_screen()
        hz = float(scr.refreshRate()) if (scr is not None and scr.refreshRate() >= 30.0) else 60.0
        hz = max(30.0, min(240.0, hz))
        # Candidate integer VSync divisors (e.g. on 144 Hz -> 144, 72, 48, 36, 24 Hz)
        divisors = (1, 2, 3, 4, 6, 8) if hz >= 100.0 else (1, 2, 3, 4)
        for div in divisors:
            period = div / hz
            if period >= (capture_ema_s + 0.0025):
                return period
        return divisors[-1] / hz

    async def _capture_producer_loop() -> None:
        """Ultra-low-latency background backdrop engine.

        - Stationary widgets & Settings Hub: uses KWin's native ``CaptureArea(hide-caller-windows=True)``
          (~1.6 ms for edge widgets, ~7 ms for Settings Hub -> locked 72-144 FPS with zero CPU compositing!).
        - Moving Settings Hub: pre-caches a ``0.5x`` ``CaptureScreen(hide-caller-windows=True)`` monitor
          texture so dragging pans purely on the GPU via ``u_uvRect`` in 0.35 ms with 1-frame velocity lead!
        - Falls back seamlessly to per-window ``CaptureWindow`` + CPU compositing if ``CaptureArea`` fails.
        """
        nonlocal capture_wakeup_event
        import time as _time

        wakeup = asyncio.Event()
        capture_wakeup_event = wakeup
        first_pass = True
        capture_ema_s = 0.008
        next_deadline = _time.monotonic()
        try:
            while glass_render_mode == "dynamic" and _any_visible_windows():
                wakeup.clear()
                visible_items = _visible_widget_items()
                if not visible_items:
                    break

                now = _time.monotonic()
                is_dragging = bool(settings_pan_screen) or (now - settings_last_move_ts) < 0.16

                # Pre-cache whole-monitor texture whenever Settings Hub is open so drags are instant 0-upload GPU pans
                sh_win = windows.get("09_settings_hub")
                if (
                    sh_win is not None
                    and sh_win.isVisible()
                    and not getattr(sh_win, "_hiding_after_fade", False)
                ):
                    sh_rect = _effective_global_rect("09_settings_hub", sh_win)
                    sh_scr = _screen_for_rect(sh_rect)
                    if sh_scr is not None:
                        sh_scr_name = sh_scr.name()
                        need_now = not daemon.wallpaper_provider.has_screen_backdrop(sh_scr_name)
                        if need_now or not is_dragging:
                            screen_ttl = 0.0 if need_now else 2.0
                            got_scr = await daemon.wallpaper_provider.capture_screen_backdrop(
                                sh_scr_name,
                                sh_scr.geometry(),
                                ttl_s=screen_ttl,
                                scale_factor=0.5,
                            )
                            if got_scr and is_dragging and settings_live_global_rect is not None:
                                _apply_settings_uv_pan(settings_live_global_rect, lead_scale=0.0)

                t0 = _time.monotonic()
                any_captured = False
                fallback_items: list[tuple[str, LayerShellWindow]] = []

                for wid, win in visible_items:
                    if not win.isVisible() or getattr(win, "_hiding_after_fade", False):
                        continue
                    # While actively UV-panning Settings Hub on the GPU, never overwrite its monitor texture!
                    if wid == "09_settings_hub" and settings_pan_screen:
                        continue
                    rect = _effective_global_rect(wid, win)
                    scr_geom = _screen_geom_for_rect(rect)
                    win_blur = float(
                        win._get_bg_blur()
                        if hasattr(win, "_get_bg_blur")
                        else getattr(win, "_appearance", {}).get("bgBlur", 0.12)
                    )
                    comp_scale = 0.5 if win_blur > 0.008 else 1.0
                    ok = await daemon.wallpaper_provider.capture_area_live(
                        wid,
                        rect,
                        scr_geom,
                        scale_factor=comp_scale,
                    )
                    if ok:
                        # Guard: if user started dragging during the await, keep the GPU pan texture intact
                        if wid == "09_settings_hub" and settings_pan_screen:
                            continue
                        if hasattr(win, "set_backdrop_uv_rect"):
                            win.set_backdrop_uv_rect(0.0, 0.0, 1.0, 1.0)
                        if hasattr(win, "bump_backdrop_revision"):
                            win.bump_backdrop_revision(live=True)
                        any_captured = True
                    else:
                        fallback_items.append((wid, win))

                # Fallback for non-KWin / headless environments without ScreenShot2 CaptureArea
                if fallback_items:
                    underlying = list(getattr(daemon, "_window_entries", []) or [])
                    desktops = list(getattr(daemon, "_desktop_entries", []) or [])
                    all_layers: list[tuple[str, Any, bool]] = []
                    for wid, win in fallback_items:
                        rect = _effective_global_rect(wid, win)
                        all_layers.extend(
                            daemon.wallpaper_provider.select_visible_layers(
                                rect, underlying, desktops
                            )
                        )
                    period_s = _select_vsync_period_s(capture_ema_s)
                    updated = False
                    if all_layers:
                        updated = await daemon.wallpaper_provider.refresh_window_captures(
                            all_layers,
                            window_ttl_s=max(0.010, period_s * 0.72),
                            desktop_ttl_s=8.0,
                        )
                    if updated or first_pass:
                        _schedule_composite(drag_only=False)
                        any_captured = True

                cap_dt = _time.monotonic() - t0
                if any_captured:
                    first_pass = False
                    capture_ema_s = 0.72 * capture_ema_s + 0.28 * cap_dt

                period_s = _select_vsync_period_s(capture_ema_s)
                if settings_pan_screen and len(visible_items) == 1:
                    # Only Settings Hub is visible and GPU UV-panning handles every drag frame
                    sleep_s = 0.05
                    next_deadline = _time.monotonic()
                else:
                    next_deadline += period_s
                    now_after = _time.monotonic()
                    if next_deadline < now_after:
                        next_deadline = now_after + 0.002
                    sleep_s = max(0.002, next_deadline - now_after)
                try:
                    await asyncio.wait_for(wakeup.wait(), timeout=sleep_s)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("Dynamic capture producer loop stopped", exc_info=True)
        finally:
            if capture_wakeup_event is wakeup:
                capture_wakeup_event = None

    def _sync_dynamic_timer() -> None:
        nonlocal capture_producer_task
        should_run = (
            (glass_render_mode == "dynamic")
            and (not _is_compositor_glass_active())
            and _any_visible_windows()
        )
        if should_run:
            if capture_producer_task is None or capture_producer_task.done():
                try:
                    capture_producer_task = asyncio.ensure_future(_capture_producer_loop())
                except RuntimeError:
                    capture_producer_task = None
            _schedule_composite(drag_only=False)
        else:
            if capture_producer_task is not None and not capture_producer_task.done():
                capture_producer_task.cancel()
            capture_producer_task = None

    async def _capture_live_backdrop(wid: str) -> bool:
        """Capture real live pixels behind ``wid`` while it is hidden (zero feedback loop)."""
        if _is_compositor_glass_active():
            return False
        win = windows.get(wid)
        if win is None or win.isVisible():
            return False
        if not hasattr(win, "global_padded_rect") or not hasattr(
            daemon.wallpaper_provider, "capture_widget_backdrop"
        ):
            return False
        ok = await daemon.wallpaper_provider.capture_widget_backdrop(
            wid, _effective_global_rect(wid, win), _screen_geom()
        )
        if ok and hasattr(win, "bump_backdrop_revision"):
            win.bump_backdrop_revision(live=True)
        return ok

    def _notify_visibility(wid: str, visible: bool) -> None:
        try:
            asyncio.ensure_future(daemon.spatial_manager.set_widget_visible(wid, visible))
        except RuntimeError:
            pass
        _sync_dynamic_timer()
        settings_svc = daemon.services.get("09_settings_hub")
        tray = getattr(settings_svc, "_tray", None) if settings_svc is not None else None
        if tray is not None and hasattr(tray, "refresh_widgets"):
            tray.refresh_widgets()

    def _apply_appearance_to_window(win: LayerShellWindow, app_cfg: dict[str, Any]) -> None:
        effective_cfg = dict(app_cfg)
        custom_tid = str(app_cfg.get("custom_theme_id", "") or "").strip()
        if custom_tid:
            try:
                from core.themes.registry import ThemeRegistry

                inst = ThemeRegistry().get_theme(custom_tid)
                if inst is not None:
                    effective_cfg.update(inst.runtime_overrides())
            except Exception:
                logger.debug("Could not resolve custom theme '%s'", custom_tid, exc_info=True)
        else:
            effective_cfg.setdefault("custom_panel_shader_url", "")
            effective_cfg.setdefault("custom_surface_shader_url", "")
            effective_cfg.setdefault("custom_panel_chrome_url", "")
            effective_cfg.setdefault("custom_surface_chrome_url", "")
            effective_cfg.setdefault("custom_overlay_image_url", "")
            effective_cfg.setdefault("custom_overlay_opacity", 0.0)
        if hasattr(win, "setWallpaperShaderEnabled"):
            win.setWallpaperShaderEnabled(bool(effective_cfg.get("wallpaper_mode", True)))
        if hasattr(win, "applyAppearance"):
            win.applyAppearance(effective_cfg)

    def _cluster_direction(group: str, prev_id: str, new_id: str) -> int:
        slots = _spot_members_for_group(group)
        if prev_id in slots and new_id in slots:
            pi = slots.index(prev_id)
            ni = slots.index(new_id)
            n = len(slots)
            if (ni - pi) % n <= n // 2:
                return 1
            return -1
        return 1

    def _show_widget(wid: str, *, pin: bool = False, on_top: bool = True) -> None:
        if not _is_widget_enabled(wid):
            return
        win = windows.get(wid)
        if win is None:
            return
        sk, zone = _effective_spot(wid)
        scr_fs = _is_screen_fullscreen(sk)
        if scr_fs and not hotspot_settings["allow_widgets_over_fullscreen"]:
            return
        _cancel_hide(wid)
        over_fs = bool(scr_fs and hotspot_settings["allow_widgets_over_fullscreen"])

        # Smooth anchor-aware liquid-glass morph when switching widgets in a grouped cluster
        skey = spot_key(sk, zone)
        spot_active_widget[skey] = wid
        group = _effective_slot_group(wid)
        _sync_all_cluster_pagers()
        if group:
            # Find any currently visible sibling widget in the same grouped cluster
            prev_id: str | None = None
            prev_win: LayerShellWindow | None = None
            was_pinned = False
            for other_id in _spot_members_for_group(group):
                if other_id == wid:
                    continue
                _cancel_hide(other_id)
                if other_id in pinned_widgets:
                    was_pinned = True
                    pinned_widgets.discard(other_id)
                ow = windows.get(other_id)
                if ow is not None and ow.isVisible() and not ow._hiding_after_fade:
                    if prev_win is None:
                        prev_id = other_id
                        prev_win = ow
                    else:
                        ow.clear_morph()
                        ow.hide()
                        _notify_visibility(other_id, False)

            effective_pin = bool(pin or was_pinned)
            if effective_pin:
                pinned_widgets.add(wid)

            if prev_win is not None and prev_id is not None:
                seq = cluster_morph_seq.get(group, 0) + 1
                cluster_morph_seq[group] = seq
                cluster_morphing_out[group] = prev_id
                direction = _cluster_direction(group, prev_id, wid)
                # Map incoming widget's global primary rect into outgoing widget's local coords
                # so top-right, bottom-left, center, etc. stay anchor-pinned during morph!
                prev_origin = prev_win.logical_origin()
                next_origin = win.logical_origin()
                target_global = win.global_primary_rect()
                target_in_prev = prev_win.clamp_rect_to_surface(
                    target_global.translated(-prev_origin)
                )

                def _complete_handoff(
                    mid_local_rect: Any,
                    *,
                    _seq: int = seq,
                    _group: str = group,
                    _prev_id: str = prev_id,
                    _prev_win: LayerShellWindow = prev_win,
                    _prev_origin: Any = prev_origin,
                    _next_origin: Any = next_origin,
                    _wid: str = wid,
                    _win: LayerShellWindow = win,
                    _dir: int = direction,
                    _pin: bool = effective_pin,
                    _on_top: bool = on_top,
                    _over_fs: bool = over_fs,
                ) -> None:
                    if cluster_morph_seq.get(_group) != _seq:
                        return
                    cluster_morphing_out.pop(_group, None)
                    if daemon.wallpaper_provider.copy_live_backdrop(_prev_id, _wid):
                        if hasattr(_win, "bump_backdrop_revision"):
                            _win.bump_backdrop_revision(live=True)
                    mid_global = mid_local_rect.translated(_prev_origin)
                    from_in_next = _win.clamp_rect_to_surface(
                        mid_global.translated(-_next_origin)
                    )
                    _win.set_overlay_over_fullscreen(_over_fs)
                    _win.set_summoned_top(_on_top or _over_fs)
                    if hasattr(_win, "setOverApp"):
                        _win.setOverApp(_on_top or _over_fs)
                    _notify_visibility(_wid, True)
                    _win.start_morph_in(from_in_next, direction=_dir, duration_ms=235)
                    _prev_win.clear_morph()
                    _prev_win.hide()
                    _notify_visibility(_prev_id, False)
                    if not _pin and not always_visible:
                        grace_ms = max(1400, int(hotspot_settings["hotspot_fade_out_delay_ms"]) + 750)
                        _schedule_hide(_wid, delay_ms=grace_ms)

                # If previous window is already mid-dissolve from a rapid click, hand off right away
                if prev_win.is_morphing() and prev_win._morph_content_opacity < 0.25:
                    _complete_handoff(prev_win.current_visible_rect())
                else:
                    prev_win.start_morph_out(
                        target_in_prev,
                        direction=direction,
                        duration_ms=90,
                        on_handoff=_complete_handoff,
                    )
                return

        def _present_now() -> None:
            if pin:
                pinned_widgets.add(wid)
            if hasattr(win, "setFullscreenPassthrough"):
                win.setFullscreenPassthrough(False)
            win.set_overlay_over_fullscreen(over_fs)
            win.set_summoned_top(on_top or over_fs)
            if hasattr(win, "setOverApp"):
                win.setOverApp(on_top or over_fs)
            _notify_visibility(wid, True)
            win.fade_in()
            if not pin and not always_visible:
                # Give user enough grace time after hotspot trigger to move pointer onto the widget
                grace_ms = max(1400, int(hotspot_settings["hotspot_fade_out_delay_ms"]) + 750)
                _schedule_hide(wid, delay_ms=grace_ms)

        if not win.isVisible() and not _is_compositor_glass_active():
            async def _capture_then_present() -> None:
                await _capture_live_backdrop(wid)
                _present_now()

            try:
                asyncio.ensure_future(_capture_then_present())
                return
            except RuntimeError:
                pass
        _present_now()

    def _show_settings() -> None:
        win = windows.get("09_settings_hub")
        if win is None:
            return

        def _present_settings() -> None:
            win.show()
            win._sync_kwin_effects()
            win.raise_()
            win.requestActivate()
            _sync_dynamic_timer()

        if not win.isVisible() and not _is_compositor_glass_active():
            async def _cap_and_show() -> None:
                await _capture_live_backdrop("09_settings_hub")
                _present_settings()

            try:
                asyncio.ensure_future(_cap_and_show())
                return
            except RuntimeError:
                pass
        _present_settings()

    def _hide_settings() -> None:
        nonlocal settings_live_global_rect, settings_pan_screen, settings_pan_geom
        nonlocal settings_drag_vx, settings_drag_vy
        win = windows.get("09_settings_hub")
        if win is None:
            return
        drag_settle_timer.stop()
        drag_end_timer.stop()
        win.hide()
        if hasattr(win, "set_backdrop_uv_rect"):
            win.set_backdrop_uv_rect(0.0, 0.0, 1.0, 1.0)
        settings_live_global_rect = None
        settings_pan_screen = ""
        settings_pan_geom = None
        settings_drag_vx = 0.0
        settings_drag_vy = 0.0
        _sync_dynamic_timer()

    def _toggle_widget(wid: str) -> None:
        if wid == "09_settings_hub":
            win = windows.get(wid)
            if win is not None and win.isVisible():
                _hide_settings()
            else:
                _show_settings()
            return
        win = windows.get(wid)
        if win is None:
            return
        if win.isVisible() and (wid in pinned_widgets or always_visible):
            pinned_widgets.discard(wid)
            _cancel_hide(wid)
            win.hide()
        else:
            _show_widget(wid, pin=True, on_top=True)

    def _on_cluster_slot_selected(from_wid: str, target_wid: str) -> None:
        if not target_wid or target_wid == from_wid or not _is_widget_enabled(target_wid):
            return
        sk, zone = _effective_spot(target_wid)
        skey = spot_key(sk, zone)
        spot_active_widget[skey] = target_wid
        if sk == "" and zone == "top_left" and target_wid in daemon.slot_mutex.slots:
            try:
                asyncio.ensure_future(daemon.slot_mutex.activate(target_wid, reason="manual"))
            except RuntimeError:
                pass
        was_pinned = from_wid in pinned_widgets
        _show_widget(target_wid, pin=was_pinned, on_top=not always_visible)

    def _on_cluster_slot_cycled(from_wid: str, delta: int) -> None:
        sk, zone = _effective_spot(from_wid)
        if not _is_spot_grouped(sk, zone):
            return
        members = _widgets_in_spot(sk, zone, enabled_only=True)
        if len(members) <= 1 or from_wid not in members:
            return
        idx = members.index(from_wid)
        target_wid = members[(idx + int(delta)) % len(members)]
        _on_cluster_slot_selected(from_wid, target_wid)

    def _toggle_all() -> None:
        nonlocal always_visible
        always_visible = not always_visible
        _sync_all_cluster_pagers()
        for wid, win in windows.items():
            if wid == "09_settings_hub":
                continue
            if not _is_widget_enabled(wid):
                pinned_widgets.discard(wid)
                _cancel_hide(wid)
                win.clear_morph()
                win.hide()
                continue
            if always_visible:
                _cancel_hide(wid)
                sk, zone = _effective_spot(wid)
                skey = spot_key(sk, zone)
                group = _effective_slot_group(wid)
                if group:
                    members = _spot_members_for_group(group)
                    active_in_spot = spot_active_widget.get(skey, members[0] if members else wid)
                    if wid == active_in_spot:
                        win.set_summoned_top(False)
                        if hasattr(win, "setOverApp"):
                            win.setOverApp(_window_overlaps_app(win))
                        win.show()
                    else:
                        win.hide()
                else:
                    win.set_summoned_top(False)
                    if hasattr(win, "setOverApp"):
                        win.setOverApp(_window_overlaps_app(win))
                    win.show()
            else:
                cluster_morph_seq.clear()
                cluster_morphing_out.clear()
                pinned_widgets.discard(wid)
                _cancel_hide(wid)
                win.clear_morph()
                win.hide()
        settings_svc = daemon.services.get("09_settings_hub")
        tray = getattr(settings_svc, "_tray", None) if settings_svc is not None else None
        if tray is not None and hasattr(tray, "refresh_widgets"):
            tray.refresh_widgets()

    def _on_hotspot_entered(screen_key: str, zone: str, mode: str) -> None:
        scr_fs = _is_screen_fullscreen(screen_key)
        if scr_fs and hotspot_settings["disable_hotspots_in_fullscreen"]:
            return
        if scr_fs and not hotspot_settings["allow_widgets_over_fullscreen"]:
            return
        on_top = mode == "edge_strip" or scr_fs
        candidates = _widgets_in_spot(screen_key, zone, enabled_only=True)
        if not candidates:
            return
        if not _is_spot_grouped(screen_key, zone):
            # Ungrouped spot: summon any hidden/fading widgets co-located here without
            # cancelling an active hide countdown on a widget the pointer just left.
            for cand_wid in candidates:
                cw = windows.get(cand_wid)
                if cw is not None and cw.isVisible() and not getattr(cw, "_hiding_after_fade", False):
                    continue
                _show_widget(cand_wid, pin=False, on_top=on_top)
            return
        # Grouped spot: if any sibling is already open and not fading out, do not re-summon
        # or cancel its fade-out timer when the pointer crosses an overhanging desktop hotspot.
        for cand_wid in candidates:
            cw = windows.get(cand_wid)
            if cw is not None and cw.isVisible() and not getattr(cw, "_hiding_after_fade", False):
                return
        skey = spot_key(screen_key, zone)
        if screen_key == "" and zone == "top_left":
            active_tl = daemon.slot_mutex.active_slot_id
            if active_tl in candidates and skey not in spot_active_widget:
                spot_active_widget[skey] = active_tl
        preferred = spot_active_widget.get(skey, "")
        target_wid = preferred if preferred in candidates else candidates[0]
        _show_widget(target_wid, pin=False, on_top=on_top)

    def _on_widget_hover(wid: str, hovered: bool) -> None:
        nonlocal music_peek_active, music_peek_restore_expanded
        if hovered:
            _cancel_hide(wid)
            if wid == "06_music_player" and music_peek_active:
                # User interacted with the peek widget; let them control expand/compact normally
                music_peek_active = False
                music_peek_restore_expanded = False
                if music_peek_restore_timer is not None and music_peek_restore_timer.isActive():
                    music_peek_restore_timer.stop()
        else:
            # Don't schedule auto-hide on an outgoing widget currently mid-morph
            if wid in cluster_morphing_out.values():
                return
            _schedule_hide(wid)

    def _on_layout_cmd(_topic: str, cmd: dict[str, Any]) -> None:
        wid = str(cmd.get("widget_id", ""))
        mode = str(cmd.get("mode", ""))
        reason = str(cmd.get("reason", ""))
        if wid == "09_settings_hub":
            if mode in ("visible", "scheduled_show"):
                _show_settings()
            elif mode in ("hidden", "hidden_mutex", "scheduled_hide"):
                _hide_settings()
            return
        win = windows.get(wid)
        if win is None:
            return
        if mode == "visible":
            # Keep visible if switched inside Top-Left mutex while Top-Left is active/pinned
            is_keybind = "keybind" in reason
            _show_widget(wid, pin=is_keybind or (wid in pinned_widgets), on_top=not always_visible)
        elif mode == "scheduled_show" and always_visible:
            _show_widget(wid, pin=False, on_top=False)
        elif mode == "hidden_mutex":
            # Let _show_widget() orchestrate the smooth liquid-glass morph handoff for mutex slots
            if reason.startswith("top_left_mutex:"):
                return
            _cancel_hide(wid)
            pinned_widgets.discard(wid)
            win.clear_morph()
            win.hide()
        elif mode in ("scheduled_hide", "hidden"):
            _cancel_hide(wid)
            win.clear_morph()
            win.hide()

    def _on_open_settings(_topic: str, _payload: dict[str, Any]) -> None:
        _show_settings()

    def _on_toggle_all_event(_topic: str, _payload: dict[str, Any]) -> None:
        _toggle_all()
        settings_svc = daemon.services.get("09_settings_hub")
        tray = getattr(settings_svc, "_tray", None) if settings_svc is not None else None
        if tray is not None and hasattr(tray, "refresh_widgets"):
            tray.refresh_widgets()

    def _toggle_widget_from_tray(wid: str) -> None:
        if wid == "09_settings_hub":
            _toggle_widget(wid)
            return
        if not _is_widget_enabled(wid):
            return
        plugin = daemon.plugins.get(wid)
        if plugin is not None and plugin.slot_group == "top_left_mutex":
            try:
                asyncio.ensure_future(_toggle_top_left_slot(wid))
            except RuntimeError:
                pass
        else:
            _toggle_widget(wid)

    def _on_toggle_widget_event(_topic: str, payload: dict[str, Any]) -> None:
        wid = str(payload.get("widget_id", "")).strip() if isinstance(payload, dict) else ""
        if not wid:
            return
        source = str(payload.get("source", "")).strip() if isinstance(payload, dict) else ""
        if source == "music_widget":
            win = windows.get(wid)
            if win is None or not _is_widget_enabled(wid):
                return
            if win.isVisible() and not getattr(win, "_hiding_after_fade", False):
                pinned_widgets.discard(wid)
                _cancel_hide(wid)
                win.clear_morph()
                win.hide()
                _notify_visibility(wid, False)
            else:
                # Preserve transient hover auto-hide instead of force-pinning the cluster
                inherit_pin = "06_music_player" in pinned_widgets
                _show_widget(wid, pin=inherit_pin, on_top=not always_visible)
            return
        _toggle_widget_from_tray(wid)

    def _get_tray_widget_states() -> dict[str, dict[str, bool]]:
        out: dict[str, dict[str, bool]] = {}
        for wid, win in windows.items():
            if wid == "09_settings_hub":
                continue
            out[wid] = {
                "enabled": _is_widget_enabled(wid),
                "visible": bool(win.isVisible() and not getattr(win, "_hiding_after_fade", False)),
            }
        return out

    async def _on_music_track_changed(_topic: str, payload: dict[str, Any]) -> None:
        nonlocal music_peek_active, music_peek_restore_expanded
        if not _is_widget_enabled("06_music_player"):
            return
        if always_visible or "06_music_player" in pinned_widgets:
            return
        music_win = windows.get("06_music_player")
        music_svc = daemon.services.get("06_music_player")
        if music_win is None or music_svc is None:
            return
        if getattr(music_svc, "is_fullscreen", False):
            return
        if music_win.isVisible() and not getattr(music_win, "_hiding_after_fade", False):
            # Already visible (either full or already peeking); extend peek timer if peeking
            if music_peek_active and not music_win._is_hovered:
                _schedule_hide("06_music_player", delay_ms=3400)
            return
        # Do not pop a compact music peek on top of an already-open grouped sibling (e.g. Storyboard)
        music_group = _effective_slot_group("06_music_player")
        if music_group:
            for sib_id in _spot_members_for_group(music_group):
                if sib_id == "06_music_player":
                    continue
                sib_win = windows.get(sib_id)
                if sib_win is not None and sib_win.isVisible() and not getattr(sib_win, "_hiding_after_fade", False):
                    return

        if music_peek_restore_timer is not None and music_peek_restore_timer.isActive():
            music_peek_restore_timer.stop()
        if music_win.isVisible() and getattr(music_win, "_hiding_after_fade", False):
            music_win._fade_anim.stop()
            music_win._hiding_after_fade = False
            music_win.hide()
        was_expanded = not bool(getattr(music_svc, "is_compact", False))
        music_peek_active = True
        music_peek_restore_expanded = was_expanded
        if was_expanded:
            await music_svc.apply_layout_mode("compact", reason="track_change_peek")
        if hasattr(music_win, "setCompactMode"):
            music_win.setCompactMode(True)

        logger.info(
            "Music track-change compact peek: %s - %s (fullscreen=%s)",
            payload.get("artist", ""),
            payload.get("title", ""),
            fullscreen_active,
        )

        if fullscreen_active:
            # Show non-interactible (100% click/hover-through) compact peek over fullscreen apps/games
            await _capture_live_backdrop("06_music_player")
            _cancel_hide("06_music_player")
            music_win.setHovered(False)
            if hasattr(music_win, "setFullscreenPassthrough"):
                music_win.setFullscreenPassthrough(True)
            music_win.set_overlay_over_fullscreen(True)
            music_win.set_summoned_top(True)
            if hasattr(music_win, "setOverApp"):
                music_win.setOverApp(True)
            _notify_visibility("06_music_player", True)
            music_win.fade_in()
            _schedule_hide("06_music_player", delay_ms=3600)
        else:
            # Show interactible compact peek over maximized apps and normal windows
            await _capture_live_backdrop("06_music_player")
            if hasattr(music_win, "setFullscreenPassthrough"):
                music_win.setFullscreenPassthrough(False)
            _cancel_hide("06_music_player")
            music_win.set_overlay_over_fullscreen(False)
            music_win.set_summoned_top(True)
            if hasattr(music_win, "setOverApp"):
                music_win.setOverApp(True)
            _notify_visibility("06_music_player", True)
            music_win.fade_in()
            _schedule_hide("06_music_player", delay_ms=3600)

    def _on_music_fullscreen_changed(_topic: str, payload: dict[str, Any]) -> None:
        nonlocal music_fs_win, music_fs_was_pinned
        enabled = bool(payload.get("enabled", False)) if isinstance(payload, dict) else False
        music_win = windows.get("06_music_player")
        music_svc = daemon.services.get("06_music_player")

        def _finish_fs_close() -> None:
            if music_fs_win is not None:
                music_fs_win.hide()
            if music_win is not None:
                if music_fs_was_pinned or always_visible:
                    _show_widget(
                        "06_music_player",
                        pin=music_fs_was_pinned,
                        on_top=not always_visible,
                    )
                else:
                    # Restore briefly right where the morph landed, then auto-hide cleanly
                    music_win.setHovered(False)
                    music_win.set_summoned_top(True)
                    if hasattr(music_win, "setOverApp"):
                        music_win.setOverApp(True)
                    music_win._set_visual_opacity(1.0)
                    if not music_win.isVisible():
                        music_win.show()
                    music_win._sync_kwin_effects()
                    _notify_visibility("06_music_player", True)
                    _schedule_hide("06_music_player", delay_ms=420)

        if enabled:
            music_fs_was_pinned = "06_music_player" in pinned_widgets
            scr = target_screen or resolve_target_screen()
            if scr is not None:
                g = scr.geometry()
                fs_size = (max(800, g.width()), max(600, g.height()))
                sx, sy = g.x(), g.y()
            else:
                fs_size = (1920, 1080)
                sx, sy = 0, 0

            # Compute exact screen-local origin rect of W1 music widget & album cover on its monitor
            if music_win is not None and music_win._target_screen is not None:
                scr = music_win._target_screen
                g = scr.geometry()
                fs_size = (g.width(), g.height())
                sx, sy = g.x(), g.y()
            margin = LayerShellWindow.SAFE_EDGE_MARGIN_PX
            ox, oy, ow, oh = float(margin), float(max(0, fs_size[1] - margin - 240)), 520.0, 240.0
            if music_win is not None:
                gp = music_win.global_primary_rect()
                if gp.width() >= 360 and gp.height() >= 100:
                    ox = float(gp.x() - sx)
                    oy = float(gp.y() - sy)
                    ow = float(gp.width())
                    oh = float(gp.height())
            cx, cy, cs = ox + 16.0, oy + 16.0, 148.0

            if music_fs_win is None and music_svc is not None:
                fs_qml = AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicFullscreenView.qml"
                music_fs_win = LayerShellWindow(
                    widget_id="06_music_player_fullscreen",
                    anchor="fullscreen_overlay",
                    qml_entry=fs_qml,
                    surface_size=fs_size,
                    theme_tokens=daemon.theme_tokens,
                    wallpaper_provider=daemon.wallpaper_provider,
                    extra_context=music_svc.get_qml_context_objects(),
                    target_screen=scr,
                    shadow_pad=0,
                )
                fs_app_cfg = daemon.config.get("appearance")
                if isinstance(fs_app_cfg, dict):
                    _apply_appearance_to_window(music_fs_win, fs_app_cfg)

                def _on_fs_escape() -> None:
                    if hasattr(music_svc, "schedule_action"):
                        music_svc.schedule_action("set_fullscreen", {"enabled": False})

                music_fs_win.escapePressed.connect(_on_fs_escape)
                root_obj = music_fs_win.rootObject()
                if root_obj is not None and hasattr(root_obj, "morphClosed"):
                    root_obj.morphClosed.connect(_finish_fs_close)

            if music_win is not None and music_win.isVisible():
                _cancel_hide("06_music_player")
                music_win.setHovered(False)
                music_win.hide()

            if music_fs_win is not None:
                music_fs_win._fade_anim.stop()
                music_fs_win._hiding_after_fade = False
                music_fs_win._set_visual_opacity(1.0)
                music_fs_win.setKeyboardInteractive(True)
                if not music_fs_win.isVisible():
                    music_fs_win.show()
                music_fs_win.raise_()
                music_fs_win.requestActivate()
                root_obj = music_fs_win.rootObject()
                if root_obj is not None and hasattr(root_obj, "beginMorphOpen"):
                    root_obj.beginMorphOpen(ox, oy, ow, oh, cx, cy, cs)
        else:
            if music_fs_win is not None and music_fs_win.isVisible():
                music_fs_win.setKeyboardInteractive(False)
                root_obj = music_fs_win.rootObject()
                if root_obj is not None and hasattr(root_obj, "beginMorphClose"):
                    root_obj.beginMorphClose()
                else:
                    _finish_fs_close()
            else:
                _finish_fs_close()

    def _window_overlaps_app(win: LayerShellWindow) -> bool:
        """Return True if any non-minimized desktop app reported by KWin sits behind ``win``."""
        rects = getattr(daemon, "_window_rects", None)
        if not rects:
            return False
        wg = win.geometry()
        wx1, wy1, wx2, wy2 = wg.x(), wg.y(), wg.x() + wg.width(), wg.y() + wg.height()
        for r in rects:
            if not isinstance(r, dict):
                continue
            if r.get("minimized") or r.get("hidden"):
                continue
            rx = int(r.get("x", 0))
            ry = int(r.get("y", 0))
            rw = int(r.get("width", r.get("w", 0)))
            rh = int(r.get("height", r.get("h", 0)))
            if rw <= 0 or rh <= 0:
                continue
            if wx1 < rx + rw and rx < wx2 and wy1 < ry + rh and ry < wy2:
                return True
        return False

    def _has_fullscreen_on_screen(scr: Any, payload: dict[str, Any] | None = None) -> bool:
        """Return True only if a fullscreen window covers the specified QScreen."""
        fs_rects = None
        if isinstance(payload, dict) and isinstance(payload.get("fullscreen_rects"), list):
            fs_rects = payload.get("fullscreen_rects")
        if fs_rects is None:
            fs_rects = getattr(daemon, "_fullscreen_rects", None)
        if not fs_rects:
            if fs_rects is None:
                if isinstance(payload, dict) and "is_fullscreen" in payload:
                    return bool(payload.get("is_fullscreen"))
                return bool(getattr(daemon, "_fullscreen_active", False))
            return False
        if scr is None:
            return True
        sg = scr.geometry()
        sw, sh = int(sg.width()), int(sg.height())
        if sw <= 0 or sh <= 0:
            return True
        sx1, sy1, sx2, sy2 = int(sg.x()), int(sg.y()), int(sg.x()) + sw, int(sg.y()) + sh
        threshold = int(sw * sh * 0.5)
        for r in fs_rects:
            if not isinstance(r, dict):
                continue
            rx = int(r.get("x", 0))
            ry = int(r.get("y", 0))
            rw = int(r.get("w", r.get("width", 0)))
            rh = int(r.get("h", r.get("height", 0)))
            if rw <= 0 or rh <= 0:
                continue
            ox = max(0, min(sx2, rx + rw) - max(sx1, rx))
            oy = max(0, min(sy2, ry + rh) - max(sy1, ry))
            if (ox * oy) >= threshold:
                return True
        return False

    def _has_fullscreen_on_target_screen(payload: dict[str, Any] | None = None) -> bool:
        return _has_fullscreen_on_screen(target_screen, payload)

    def _refresh_all_screen_fullscreen(payload: dict[str, Any] | None = None) -> None:
        nonlocal fullscreen_active
        keys: set[str] = {""}
        for wid in windows:
            if wid != "09_settings_hub":
                keys.add(_effective_screen_key(wid))
        for sk in keys:
            screen_fullscreen_map[sk] = _has_fullscreen_on_screen(_resolve_screen_by_key(sk), payload)
        new_main_fs = bool(screen_fullscreen_map.get("", False))
        changed = new_main_fs != fullscreen_active
        fullscreen_active = new_main_fs
        if changed:
            logger.info("Target-monitor fullscreen state changed: %s", fullscreen_active)
        _sync_hotspot_settings()
        for wid, win in windows.items():
            if wid == "09_settings_hub":
                continue
            sk = _effective_screen_key(wid)
            scr_fs = _is_screen_fullscreen(sk)
            if scr_fs:
                if hotspot_settings["fullscreen_gaming_hide"] or not hotspot_settings["allow_widgets_over_fullscreen"]:
                    _cancel_hide(wid)
                    pinned_widgets.discard(wid)
                    win.clear_morph()
                    win.set_overlay_over_fullscreen(False)
                    if win.isVisible():
                        win.hide()
                        _notify_visibility(wid, False)
                elif hotspot_settings["allow_widgets_over_fullscreen"] and win.isVisible():
                    win.set_overlay_over_fullscreen(True)
            else:
                if hasattr(win, "setFullscreenPassthrough"):
                    win.setFullscreenPassthrough(False)
                win.set_overlay_over_fullscreen(False)

    def _apply_fullscreen_state(_new_fs: bool) -> None:
        _refresh_all_screen_fullscreen(None)

    def _on_kwin_windows_updated(_topic: str, payload: dict[str, Any]) -> None:
        nonlocal settings_live_global_rect, settings_last_move_ts, kwin_first_update_logged
        import time as _time
        from PySide6.QtCore import QRect

        if not kwin_first_update_logged:
            kwin_first_update_logged = True
            logger.info(
                "KWin WindowTracker live: %d external windows, %d desktop surfaces",
                len(getattr(daemon, "_window_entries", []) or []),
                len(getattr(daemon, "_desktop_entries", []) or []),
            )
        settings_moved = False
        sr = payload.get("settings_rect") if isinstance(payload, dict) else None
        if isinstance(sr, dict) and all(k in sr for k in ("x", "y", "w", "h")):
            if int(sr["w"]) > 0 and int(sr["h"]) > 0:
                new_rect = QRect(int(sr["x"]), int(sr["y"]), int(sr["w"]), int(sr["h"]))
                if settings_live_global_rect != new_rect:
                    settings_live_global_rect = new_rect
                    settings_last_move_ts = _time.monotonic()
                    settings_moved = True
        _refresh_all_screen_fullscreen(payload)
        for wid, win in windows.items():
            if wid == "09_settings_hub" or not hasattr(win, "setOverApp"):
                continue
            win.setOverApp(bool(getattr(win, "_summoned_layer_top", False)) or _window_overlaps_app(win))
        if glass_render_mode == "dynamic" and not _is_compositor_glass_active() and _any_visible_windows():
            if capture_wakeup_event is not None:
                capture_wakeup_event.set()
            # When Settings Hub is actively UV-panning on GPU, _on_settings_rect_fast already
            # updated the GPU uniform synchronously (0.03 ms); only run CPU fallback if not panning.
            if not settings_pan_screen:
                _schedule_composite(drag_only=settings_moved)

    def _on_fullscreen_changed(_topic: str, payload: dict[str, Any]) -> None:
        _refresh_all_screen_fullscreen(payload)

    def _on_config_updated(_topic: str, payload: dict[str, Any]) -> None:
        nonlocal glass_render_mode, ai_features_enabled
        cfg = payload.get("config") if isinstance(payload, dict) else None
        if not isinstance(cfg, dict):
            return
        app_cfg = cfg.get("appearance")
        if isinstance(app_cfg, dict):
            new_render_mode = str(app_cfg.get("glass_render_mode", glass_render_mode)).strip().lower()
            if new_render_mode in ("dynamic", "prerendered") and new_render_mode != glass_render_mode:
                glass_render_mode = new_render_mode
                if new_render_mode == "dynamic":
                    kwin_glass.refresh_availability(try_autoload=True)
                _sync_compositor_glass_state()
            for _wid, win in windows.items():
                _apply_appearance_to_window(win, app_cfg)
            if music_fs_win is not None:
                _apply_appearance_to_window(music_fs_win, app_cfg)
        prev_ai_enabled = ai_features_enabled
        ai_features_enabled = is_ai_features_enabled(cfg)
        en_cfg = cfg.get("enabled_widgets")
        if isinstance(en_cfg, dict) or prev_ai_enabled != ai_features_enabled:
            if isinstance(en_cfg, dict):
                enabled_widgets.clear()
                for k, v in en_cfg.items():
                    enabled_widgets[str(k)] = bool(v)
            if not ai_features_enabled:
                enabled_widgets["07_ai_assistant"] = False
            _sync_disabled_slots()
            _sync_ungrouped_offsets()
            _sync_all_cluster_pagers()
            _sync_hotspot_settings()
            for wid, win in windows.items():
                if wid == "09_settings_hub":
                    continue
                if not _is_widget_enabled(wid):
                    _cancel_hide(wid)
                    pinned_widgets.discard(wid)
                    win.clear_morph()
                    if win.isVisible():
                        win.hide()
                        _notify_visibility(wid, False)
            settings_svc = daemon.services.get("09_settings_hub")
            tray = getattr(settings_svc, "_tray", None) if settings_svc is not None else None
            if tray is not None and hasattr(tray, "refresh_widgets"):
                tray.refresh_widgets()
        layout_changed = False
        wa_cfg = cfg.get("widget_anchors")
        if isinstance(wa_cfg, dict):
            for wid, raw_zone in wa_cfg.items():
                wid_s = str(wid)
                zone_s = str(raw_zone).strip().lower()
                if wid_s == "09_settings_hub" or zone_s not in EDGE_ZONES:
                    continue
                prev_zone = _effective_anchor(wid_s)
                widget_anchors[wid_s] = zone_s
                if prev_zone != zone_s:
                    layout_changed = True
                    win = windows.get(wid_s)
                    if win is not None and hasattr(win, "set_anchor"):
                        win.set_anchor(zone_s)
        ws_cfg = cfg.get("widget_screens")
        if isinstance(ws_cfg, dict):
            for wid, raw_scr in ws_cfg.items():
                wid_s = str(wid)
                if wid_s == "09_settings_hub":
                    continue
                scr_s = str(raw_scr or "").strip()
                if scr_s.lower() in ("primary", "main", "default"):
                    scr_s = ""
                prev_scr = _effective_screen_key(wid_s)
                widget_screens[wid_s] = scr_s
                if prev_scr != scr_s:
                    layout_changed = True
                    win = windows.get(wid_s)
                    if win is not None and hasattr(win, "set_target_screen"):
                        win.set_target_screen(_resolve_screen_by_key(scr_s))
        zg_cfg = cfg.get("zone_groups")
        if isinstance(zg_cfg, dict):
            new_groups = {str(k): bool(v) for k, v in zg_cfg.items()}
            if new_groups != zone_groups:
                zone_groups.clear()
                zone_groups.update(new_groups)
                layout_changed = True
        if layout_changed:
            _sync_disabled_slots()
            _sync_ungrouped_offsets()
            _sync_all_cluster_pagers()
            _sync_hotspot_settings()
            # If a spot was just grouped while multiple siblings were visible, keep only active visible
            seen_groups: set[str] = set()
            for wid in list(windows.keys()):
                if wid == "09_settings_hub":
                    continue
                grp = _effective_slot_group(wid)
                if not grp or grp in seen_groups:
                    continue
                seen_groups.add(grp)
                members = _spot_members_for_group(grp)
                sk, z = _effective_spot(wid)
                active_id = spot_active_widget.get(spot_key(sk, z), members[0] if members else wid)
                visible_members = [
                    m for m in members
                    if (w := windows.get(m)) is not None and w.isVisible() and not w._hiding_after_fade
                ]
                if len(visible_members) > 1:
                    keep = active_id if active_id in visible_members else visible_members[0]
                    spot_active_widget[spot_key(sk, z)] = keep
                    for m in visible_members:
                        if m != keep:
                            ow = windows.get(m)
                            if ow is not None:
                                ow.clear_morph()
                                ow.hide()
                                _notify_visibility(m, False)
                    _sync_all_cluster_pagers()
        sp_cfg = cfg.get("spatial_rules")
        if isinstance(sp_cfg, dict):
            for k in (
                "hotspot_dwell_ms",
                "hotspot_max_speed_px_s",
                "hotspot_fade_out_delay_ms",
                "disable_hotspots_in_fullscreen",
                "allow_widgets_over_fullscreen",
                "fullscreen_gaming_hide",
            ):
                if k in sp_cfg:
                    hotspot_settings[k] = sp_cfg[k]
            _sync_hotspot_settings()
            if fullscreen_active:
                allow_over = bool(hotspot_settings["allow_widgets_over_fullscreen"])
                for wid, win in windows.items():
                    if wid == "09_settings_hub":
                        continue
                    win.set_overlay_over_fullscreen(allow_over and win.isVisible())
                    if not allow_over and win.isVisible():
                        _cancel_hide(wid)
                        pinned_widgets.discard(wid)
                        win.hide()
                        _notify_visibility(wid, False)

    setup_win_holder: dict[str, Any] = {"win": None, "svc": None}

    def _open_setup_wizard() -> None:
        existing = setup_win_holder.get("win")
        if existing is not None:
            existing.show()
            existing.raise_()
            existing.requestActivate()
            return
        from widgets.w00_setup_wizard.service import SetupWizardService

        def _on_setup_done(new_cfg: dict[str, Any]) -> None:
            daemon.config = new_cfg
            w = setup_win_holder.get("win")
            if w is not None:
                w.hide()
                w.deleteLater()
            setup_win_holder["win"] = None
            setup_win_holder["svc"] = None
            try:
                asyncio.ensure_future(
                    daemon.ipc_bus.publish(
                        "config_updated",
                        {
                            "changed_sections": [
                                "appearance",
                                "enabled_widgets",
                                "widget_anchors",
                                "zone_groups",
                                "spatial_rules",
                                "ai_companion",
                            ],
                            "config": new_cfg,
                        },
                    )
                )
            except RuntimeError:
                pass

        wiz_svc = SetupWizardService(daemon=daemon, on_finish=_on_setup_done)
        wiz_win = LayerShellWindow(
            widget_id="00_setup_wizard",
            anchor="center_overlay",
            qml_entry=AppPaths.SRC_DIR / "widgets" / "w00_setup_wizard" / "SetupWizard.qml",
            surface_size=(980, 680),
            rest_primary_size=(980, 680),
            theme_tokens=daemon.theme_tokens,
            wallpaper_provider=daemon.wallpaper_provider,
            extra_context={"SetupService": wiz_svc.bridge},
            target_screen=target_screen,
        )
        wiz_win.set_kwin_glass_client(kwin_glass)
        wiz_win.set_compositor_glass_enabled(_is_compositor_glass_active())
        wiz_svc.bridge.appearancePreviewChanged.connect(
            lambda app_d: _apply_appearance_to_window(wiz_win, dict(app_d))
        )
        _apply_appearance_to_window(wiz_win, dict(wiz_svc.config.get("appearance", {})))
        setup_win_holder["svc"] = wiz_svc
        setup_win_holder["win"] = wiz_win
        wiz_win.show()
        wiz_win.raise_()

    async def _boot() -> None:
        nonlocal fullscreen_active
        is_first_run = not daemon.config_path.exists()
        plugins = daemon.discover_plugins()
        await daemon.start()
        fullscreen_active = _has_fullscreen_on_target_screen()
        daemon.ipc_bus.subscribe("layout_cmd", _on_layout_cmd)
        daemon.ipc_bus.subscribe("slot_changed", lambda _t, _p: _sync_all_cluster_pagers())
        daemon.ipc_bus.subscribe("open_settings", _on_open_settings)
        daemon.ipc_bus.subscribe("open_setup_wizard", lambda _t, _p: _open_setup_wizard())
        daemon.ipc_bus.subscribe("toggle_all_widgets", _on_toggle_all_event)
        daemon.ipc_bus.subscribe("toggle_widget", _on_toggle_widget_event)
        daemon.ipc_bus.subscribe("music_fullscreen_changed", _on_music_fullscreen_changed)
        daemon.ipc_bus.subscribe("music_track_changed", _on_music_track_changed)
        daemon.ipc_bus.subscribe("config_updated", _on_config_updated)
        daemon.window_tracker.set_fast_settings_callback(_on_settings_rect_fast)
        daemon.ipc_bus.subscribe("kwin_windows_updated", _on_kwin_windows_updated)
        daemon.ipc_bus.subscribe("fullscreen_changed", _on_fullscreen_changed)
        daemon.keybinds.bind_callback("toggle_all_widgets", lambda _a: _toggle_all())

        # Wire Settings hub close button & tray context menu actions cleanly
        settings_svc = daemon.services.get("09_settings_hub")
        if settings_svc is not None:
            if hasattr(settings_svc, "set_kwin_glass_client"):
                settings_svc.set_kwin_glass_client(kwin_glass)
            if hasattr(settings_svc, "set_kwin_glass_status"):
                settings_svc.set_kwin_glass_status(_is_compositor_glass_active(), kwin_glass.plugin_version)
            bridge = getattr(settings_svc, "bridge", None)
            if bridge is not None and hasattr(bridge, "hubCloseRequested"):
                bridge.hubCloseRequested.connect(_hide_settings)
            tray = getattr(settings_svc, "_tray", None)
            if tray is not None and hasattr(tray, "set_callbacks"):
                tray.set_callbacks(
                    on_open_settings=_show_settings,
                    on_toggle_all=_toggle_all,
                    on_toggle_widget=_toggle_widget_from_tray,
                    on_quit=loop.stop,
                    get_widget_states=_get_tray_widget_states,
                    get_all_visible=lambda: always_visible,
                )

        # Each widget keeps its own exact surface_size so W1 hugs any screen edge cleanly
        # across all 9 anchor zones; cross-size cluster morphs convert via global_primary_rect().
        active_tl = daemon.slot_mutex.active_slot_id
        for plugin in plugins:
            svc = daemon.services.get(plugin.widget_id)
            extra_ctx = svc.get_qml_context_objects() if svc is not None else {}
            surf = plugin.surface_size or plugin.expanded_size
            win_scr = (
                target_screen
                if plugin.widget_id == "09_settings_hub"
                else _resolve_screen_by_key(_effective_screen_key(plugin.widget_id))
            )
            win = LayerShellWindow(
                widget_id=plugin.widget_id,
                anchor=_effective_anchor(plugin.widget_id),
                qml_entry=plugin.qml_entry,
                surface_size=surf,
                rest_primary_size=plugin.expanded_size,
                theme_tokens=daemon.theme_tokens,
                wallpaper_provider=daemon.wallpaper_provider,
                extra_context=extra_ctx,
                target_screen=win_scr,
                summoned_layer_top=not always_visible,
            )
            win.set_kwin_glass_client(kwin_glass)
            win.set_compositor_glass_enabled(_is_compositor_glass_active())
            win.hoverChanged.connect(_on_widget_hover)
            win.clusterSlotSelected.connect(_on_cluster_slot_selected)
            win.clusterSlotCycled.connect(_on_cluster_slot_cycled)
            win.visibleChanged.connect(lambda vis, w=plugin.widget_id: _notify_visibility(w, bool(vis)))
            init_app_cfg = daemon.config.get("appearance")
            if isinstance(init_app_cfg, dict):
                _apply_appearance_to_window(win, init_app_cfg)
            # Initialize visibility tracking cleanly (all widgets start hidden unless always_visible)
            await daemon.spatial_manager.set_widget_visible(plugin.widget_id, False)
            windows[plugin.widget_id] = win

            if plugin.slot_group == "top_left_mutex":
                daemon.keybinds.bind_callback(
                    plugin.widget_id,
                    lambda _a, w=plugin.widget_id: _toggle_top_left_slot(w),
                )
                if always_visible and plugin.widget_id == active_tl and _is_widget_enabled(plugin.widget_id):
                    win.show()
            elif plugin.anchor == "center_overlay":
                daemon.keybinds.bind_callback(
                    plugin.widget_id,
                    lambda _a, w=plugin.widget_id: _toggle_widget(w),
                )
                if open_settings_on_boot:
                    _show_settings()
            else:
                daemon.keybinds.bind_callback(
                    plugin.widget_id,
                    lambda _a, w=plugin.widget_id: _toggle_widget(w),
                )
                if always_visible and _is_widget_enabled(plugin.widget_id):
                    win.show()

        # Sync dynamic cluster pagers, ungrouped side-by-side offsets, and multi-screen hotspots
        _sync_ungrouped_offsets()
        _sync_all_cluster_pagers()
        for zone in EDGE_ZONES:
            _ensure_hotspot("", zone, "desktop_area")
            _ensure_hotspot("", zone, "edge_strip")
        _sync_hotspot_settings()
        if open_setup_on_boot or is_first_run:
            _open_setup_wizard()

        visible_count = sum(1 for w in windows.values() if w.isVisible())
        logger.info(
            "Smart Widget Shell booted with %d widgets (%d visible, %d dual-layer hotspots active, always_visible=%s).",
            len(windows),
            visible_count,
            len(hotspots),
            always_visible,
        )

    async def _toggle_top_left_slot(wid: str) -> None:
        win = windows.get(wid)
        if (
            win is not None
            and win.isVisible()
            and daemon.slot_mutex.active_slot_id == wid
            and wid in pinned_widgets
        ):
            pinned_widgets.discard(wid)
            _cancel_hide(wid)
            win.hide()
            return
        pinned_widgets.add(wid)
        await daemon.slot_mutex.activate(wid, reason="keybind")

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, loop.stop)
        except NotImplementedError:
            pass

    with loop:
        boot_task = loop.create_task(_boot())

        def _on_boot_done(task: asyncio.Task[None]) -> None:
            if not task.cancelled() and task.exception() is not None:
                logger.error("Smart Widget Shell boot failed", exc_info=task.exception())
                loop.stop()

        boot_task.add_done_callback(_on_boot_done)
        try:
            loop.run_forever()
        finally:
            try:
                kwin_glass.clear_all()
            except Exception:
                pass
            if capture_producer_task is not None and not capture_producer_task.done():
                capture_producer_task.cancel()
            if not boot_task.done():
                boot_task.cancel()
            for hs in hotspots.values():
                try:
                    hs.close()
                except Exception:
                    pass
            if music_fs_win is not None:
                try:
                    music_fs_win.close()
                except Exception:
                    pass
            for win in windows.values():
                try:
                    win.close()
                except Exception:
                    pass
            # Release D-Bus WindowTracker ownership first so a restarted instance can bind immediately
            try:
                loop.run_until_complete(asyncio.wait_for(daemon.window_tracker.stop(), timeout=0.5))
            except Exception:
                pass
            try:
                loop.run_until_complete(asyncio.wait_for(daemon.stop(), timeout=2.5))
            except Exception:
                pass
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smart Desktop Widget System")
    parser.add_argument("--headless", action="store_true", help="Run CoreDaemon without GUI windows")
    parser.add_argument(
        "--open-settings", action="store_true", help="Open Settings Hub immediately on startup"
    )
    parser.add_argument(
        "--setup", action="store_true", help="Open the 6-step First-Run Setup Wizard"
    )
    parser.add_argument(
        "--no-ai",
        action="store_true",
        help="Disable integrated AI features for this session (zero AI footprint)",
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging")
    args = parser.parse_args(argv)

    _configure_logging(args.verbose)
    if args.headless:
        daemon = CoreDaemon()
        return asyncio.run(_run_headless_daemon(daemon, disable_ai=args.no_ai))
    return _run_qt_shell(
        open_settings_on_boot=args.open_settings,
        open_setup_on_boot=args.setup,
        disable_ai=args.no_ai,
    )


if __name__ == "__main__":
    raise SystemExit(main())
