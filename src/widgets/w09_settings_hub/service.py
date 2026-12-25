"""Widget 09 (Settings, Auto-Display Schedules & Keybinds Hub) service & QML bridge."""
from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import logging
import re
import shutil
import subprocess
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from core.daemon.plugin_api import BaseWidgetService
from core.daemon.slot_mutex import DEFAULT_TOP_LEFT_SLOTS
from core.daemon.theme_watcher import (
    AI_BUBBLE_FILL_RGBA,
    AI_BUBBLE_OUTLINE_RGBA,
    derive_user_bubble_colors,
)
from core.packages.widget_manager import WidgetPackageManager
from core.paths import AppPaths, load_design_tokens
from core.themes.registry import ThemeRegistry
from widgets.w09_settings_hub.config_store import (
    ANCHOR_ZONE_LABELS,
    ANCHOR_ZONE_ORDER,
    DEFAULT_WIDGET_ANCHORS,
    LAYOUT_PRESETS,
    STYLE_PRESET_KEYS,
    UI_STYLE_IDS,
    UI_STYLE_METADATA,
    WIDGET_LABELS,
    WIDGET_METADATA,
    ConfigStore,
    TrayMenuController,
    build_default_config,
    build_default_glass_mode_presets,
    build_default_style_presets,
    build_default_widget_anchors,
    build_default_widget_screens,
    build_default_zone_groups,
    compute_effective_inner_radius_scale,
    is_ai_features_enabled,
    spot_key,
    validate_and_normalize_config,
)

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

_SLOT_DISPLAY_NAMES: dict[str, str] = {
    "02_anime_planning": "02 Anime Planning",
    "03_osu_profile": "03 osu! Profile",
    "04_steam_releases": "04 Steam Library",
    "08_mailbox_notifications": "08 Mailbox & Alerts",
}


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int] | None:
    s = hex_color.strip().lstrip("#")
    if len(s) != 6:
        return None
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return None


def _rgba_to_hex(rgba: tuple[int, int, int, int]) -> str:
    return f"#{rgba[0]:02x}{rgba[1]:02x}{rgba[2]:02x}"


_WPCTL_NODE_RE = re.compile(r"^[^\d*]*?(\*)?\s*(\d+)\.\s*(.+?)\s*(?:\[[^\]]*\])?\s*$")
_INTERNAL_AUDIO_PATTERNS: tuple[str, ...] = (
    "smartwidget_ai_voice_out",
    "smartwidget_discord_ai_mic",
    "smart_ai_virtual_mic",
    "smart_ai_tts_sink",
)


def parse_wpctl_audio_devices(
    stdout: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse PipeWire hardware Sinks (outputs) and Sources (inputs) from ``wpctl status``."""
    outputs: list[dict[str, Any]] = []
    inputs: list[dict[str, Any]] = []
    in_audio = False
    section: str | None = None

    for raw_line in (stdout or "").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped == "Audio":
            in_audio = True
            section = None
            continue
        if stripped in ("Video", "Settings") or stripped.startswith(("Video ", "Settings ")):
            in_audio = False
            section = None
            continue
        if not in_audio:
            continue

        clean_header = stripped.lstrip("│├└─ ").strip()
        if clean_header.startswith("Sinks:"):
            section = "sinks"
            continue
        if clean_header.startswith("Sources:"):
            section = "sources"
            continue
        if clean_header.startswith(("Devices:", "Filters:", "Streams:", "Endpoints:")):
            section = None
            continue
        if section not in ("sinks", "sources"):
            continue

        match = _WPCTL_NODE_RE.match(stripped)
        if not match:
            continue
        star, id_str, raw_name = match.groups()
        name = re.sub(r"\s+", " ", raw_name).strip()
        low = name.lower()
        if not name or any(pat in low for pat in _INTERNAL_AUDIO_PATTERNS):
            continue
        if section == "sources" and low.endswith(".monitor"):
            continue
        entry = {
            "id": int(id_str),
            "name": name,
            "is_default": bool(star),
        }
        if section == "sinks":
            outputs.append(entry)
        else:
            inputs.append(entry)

    return outputs, inputs


def _expand_path_exists(raw_path: str) -> bool:
    if not raw_path or not raw_path.strip():
        return False
    try:
        return Path(raw_path.strip()).expanduser().exists()
    except Exception:
        return False


class SettingsService(QObject):
    """PySide6 QObject bridge exposed to SettingsHub.qml as ``SettingsService``."""

    configChanged = Signal()
    previewChanged = Signal()
    schedulesChanged = Signal()
    keybindsChanged = Signal()
    accountsChanged = Signal()
    audioChanged = Signal()
    aiConfigChanged = Signal()
    diagnosticsChanged = Signal()
    statusMessageChanged = Signal()
    hubCloseRequested = Signal()

    def __init__(self, owner: "SettingsHubService", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._owner = owner

    # -- Tab 1: Appearance & Glass -----------------------------------------

    @Property(str, notify=configChanged)
    def uiStyle(self) -> str:  # noqa: N802
        return str(self._owner.config["appearance"].get("ui_style", "tactile_soft"))

    @Property(bool, notify=configChanged)
    def glassLightMode(self) -> bool:  # noqa: N802
        return bool(self._owner.config["appearance"].get("glass_light_mode", False))

    @Property("QVariantList", constant=True)
    def availableUiStyles(self) -> list[dict[str, str]]:  # noqa: N802
        return [dict(item) for item in UI_STYLE_METADATA]

    @Property(bool, notify=configChanged)
    def neuroEdgeEnabled(self) -> bool:  # noqa: N802
        return bool(self._owner.config["appearance"].get("neuro_edge_enabled", False))

    @Property(float, notify=configChanged)
    def neuroEdgeIntensity(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("neuro_edge_intensity", 0.55))

    @Property(float, notify=configChanged)
    def neuroPanelTone(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("neuro_panel_tone", 0.0))

    @Property(float, notify=configChanged)
    def neuroShadowStrength(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("neuro_shadow_strength", 1.0))

    @Property(str, notify=configChanged)
    def surfaceColorHex(self) -> str:  # noqa: N802
        return str(self._owner.config["appearance"].get("surface_color_hex", "#141c28"))

    @Property(float, notify=configChanged)
    def surfaceOpacity(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("surface_opacity", 0.22))

    @Property(float, notify=configChanged)
    def grainStrength(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("grain_strength", 0.0))

    @Property(str, notify=configChanged)
    def glassRenderMode(self) -> str:  # noqa: N802
        return str(self._owner.config["appearance"].get("glass_render_mode", "dynamic"))

    @Property(bool, notify=diagnosticsChanged)
    def kwinGlassActive(self) -> bool:  # noqa: N802
        return bool(self._owner.kwin_glass_active)

    @Property(str, notify=diagnosticsChanged)
    def kwinGlassVersion(self) -> str:  # noqa: N802
        return str(self._owner.kwin_glass_version)

    @Property(float, notify=configChanged)
    def mediaTintIntensity(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("media_tint_intensity", 0.42))

    @Property(bool, notify=configChanged)
    def wallpaperMode(self) -> bool:  # noqa: N802
        return bool(self._owner.config["appearance"]["wallpaper_mode"])

    @Property(float, notify=configChanged)
    def glassGain(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"]["glass_gain"])

    @Property(float, notify=configChanged)
    def bgBlur(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"]["bg_blur"])

    @Property(float, notify=configChanged)
    def edgeBlur(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"]["edge_blur"])

    @Property(float, notify=configChanged)
    def saturation(self) -> float:
        return float(self._owner.config["appearance"]["saturation"])

    @Property(float, notify=configChanged)
    def contrast(self) -> float:
        return float(self._owner.config["appearance"]["contrast"])

    @Property(int, notify=configChanged)
    def wallpaperRadiusPx(self) -> int:  # noqa: N802
        return int(self._owner.config["appearance"]["wallpaper_radius_px"])

    @Property(int, notify=configChanged)
    def compactRadiusPx(self) -> int:  # noqa: N802
        return int(self._owner.config["appearance"]["compact_radius_px"])

    @Property(float, notify=configChanged)
    def innerRadiusScale(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("inner_radius_scale", -1.0))

    @Property(float, notify=configChanged)
    def effectiveInnerRadiusScale(self) -> float:  # noqa: N802
        app = self._owner.config["appearance"]
        return compute_effective_inner_radius_scale(
            app.get("wallpaper_radius_px", 25),
            app.get("inner_radius_scale", -1.0),
        )

    @Property(float, notify=configChanged)
    def scaleFactorOverride(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"]["scale_factor_override"])

    @Property(str, notify=configChanged)
    def accentOverrideHex(self) -> str:  # noqa: N802
        return str(self._owner.config["appearance"]["accent_override_hex"])

    @Property(str, notify=previewChanged)
    def previewAccentHex(self) -> str:  # noqa: N802
        return str(self._owner.bubble_preview["kde_accent_hex"])

    @Property(str, notify=previewChanged)
    def previewUserBubbleFillHex(self) -> str:  # noqa: N802
        return str(self._owner.bubble_preview["fill_hex"])

    @Property(str, notify=previewChanged)
    def previewUserBubbleOutlineHex(self) -> str:  # noqa: N802
        return str(self._owner.bubble_preview["outline_hex"])

    @Property("QVariantList", notify=previewChanged)
    def previewUserBubbleFillRgba(self) -> list[int]:  # noqa: N802
        return list(self._owner.bubble_preview["fill_rgba"])

    @Property(str, notify=previewChanged)
    def previewAiBubbleFillHex(self) -> str:  # noqa: N802
        return _rgba_to_hex(AI_BUBBLE_FILL_RGBA)

    @Property(str, notify=previewChanged)
    def previewAiBubbleOutlineHex(self) -> str:  # noqa: N802
        return _rgba_to_hex(AI_BUBBLE_OUTLINE_RGBA)

    @Slot(str, "QVariant")
    def setAppearanceParam(self, key: str, value: Any) -> None:  # noqa: N802
        self._owner.update_appearance_param(key, value)

    @Slot(str)
    def previewBubbleColors(self, hex_str: str) -> None:  # noqa: N802
        self._owner.update_appearance_param("accent_override_hex", hex_str)

    @Slot()
    def saveAppearance(self) -> None:  # noqa: N802
        self._owner.schedule_save(
            changed_sections=["appearance"],
            message="Appearance saved",
            immediate=True,
        )

    @Slot()
    def resetAppearanceDefaults(self) -> None:  # noqa: N802
        self._owner.reset_appearance_defaults()

    # -- Tab 1/2: Widgets, Schedules & Spatial Rules -----------------------

    @Property("QVariantList", notify=schedulesChanged)
    def widgetsList(self) -> list[dict[str, Any]]:  # noqa: N802
        return self._owner.get_widgets_list()

    @Property(int, notify=schedulesChanged)
    def enabledWidgetsCount(self) -> int:  # noqa: N802
        return sum(1 for item in self._owner.get_widgets_list() if item.get("widget_enabled"))

    @Property(int, notify=schedulesChanged)
    def totalWidgetsCount(self) -> int:  # noqa: N802
        return len(self._owner.get_widgets_list())

    @Slot(str, bool)
    def setWidgetEnabled(self, widget_id: str, enabled: bool) -> None:  # noqa: N802
        self._owner.set_widget_enabled(widget_id, bool(enabled))

    @Property("QVariantList", notify=schedulesChanged)
    def schedulesList(self) -> list[dict[str, Any]]:  # noqa: N802
        return self._owner.get_schedules_list()

    @Property(str, notify=schedulesChanged)
    def topLeftDefaultSlot(self) -> str:  # noqa: N802
        return str(self._owner.config["spatial_rules"]["top_left_default_slot"])

    @Property("QVariantList", constant=True)
    def anchorZones(self) -> list[dict[str, str]]:  # noqa: N802
        return [
            {"id": zid, "label": ANCHOR_ZONE_LABELS.get(zid, zid)}
            for zid in ANCHOR_ZONE_ORDER
        ]

    @Property("QVariantMap", notify=schedulesChanged)
    def widgetAnchors(self) -> dict[str, str]:  # noqa: N802
        anchors = self._owner.config.get("widget_anchors", {})
        return {str(k): str(v) for k, v in anchors.items()}

    @Property("QVariantMap", notify=schedulesChanged)
    def widgetScreens(self) -> dict[str, str]:  # noqa: N802
        screens = self._owner.config.get("widget_screens", {})
        return {str(k): str(v) for k, v in screens.items()}

    @Property("QVariantMap", notify=schedulesChanged)
    def zoneGroups(self) -> dict[str, bool]:  # noqa: N802
        groups = self._owner.config.get("zone_groups", {})
        return {str(k): bool(v) for k, v in groups.items()}

    @Property("QVariantList", notify=schedulesChanged)
    def availableScreens(self) -> list[dict[str, Any]]:  # noqa: N802
        return self._owner.get_available_screens()

    @Property(str, notify=schedulesChanged)
    def anchorDropMode(self) -> str:  # noqa: N802
        return str(self._owner.config.get("spatial_rules", {}).get("anchor_drop_mode", "stack"))

    @Slot(str, str, str)
    def setWidgetAnchor(self, widget_id: str, target_anchor: str, drop_mode: str = "") -> None:  # noqa: N802
        self._owner.set_widget_anchor(widget_id, target_anchor, drop_mode=drop_mode)

    @Slot(str, str, str, str)
    def setWidgetPlacement(
        self, widget_id: str, target_anchor: str, target_screen: str = "", drop_mode: str = ""
    ) -> None:  # noqa: N802
        self._owner.set_widget_placement(
            widget_id, target_anchor, target_screen=target_screen, drop_mode=drop_mode
        )

    @Slot(str, str, bool)
    def setZoneGrouped(self, screen_key: str, zone_id: str, grouped: bool) -> None:  # noqa: N802
        self._owner.set_zone_grouped(screen_key, zone_id, bool(grouped))

    @Slot()
    def resetWidgetAnchors(self) -> None:  # noqa: N802
        self._owner.reset_widget_anchors()

    @Slot(str)
    def setAnchorDropMode(self, mode: str) -> None:  # noqa: N802
        self._owner.set_anchor_drop_mode(mode)

    @Property("QVariantList", notify=schedulesChanged)
    def topLeftSlotChoices(self) -> list[dict[str, str]]:  # noqa: N802
        anchors = self._owner.config.get("widget_anchors", DEFAULT_WIDGET_ANCHORS)
        tl_ids = [
            wid
            for wid in WIDGET_LABELS
            if wid != "09_settings_hub" and anchors.get(wid) == "top_left"
        ]
        if not tl_ids:
            tl_ids = list(DEFAULT_TOP_LEFT_SLOTS)
        return [
            {"id": sid, "label": WIDGET_LABELS.get(sid, _SLOT_DISPLAY_NAMES.get(sid, sid))}
            for sid in tl_ids
        ]

    @Property(bool, notify=schedulesChanged)
    def autoTuckEnabled(self) -> bool:  # noqa: N802
        return bool(self._owner.config["spatial_rules"]["auto_tuck_enabled"])

    @Property(bool, notify=schedulesChanged)
    def fullscreenGamingHide(self) -> bool:  # noqa: N802
        return bool(self._owner.config["spatial_rules"]["fullscreen_gaming_hide"])

    @Property(bool, notify=schedulesChanged)
    def autoMiniOnOverlap(self) -> bool:  # noqa: N802
        return bool(self._owner.config["spatial_rules"]["auto_mini_on_overlap"])

    @Property(int, notify=schedulesChanged)
    def hotspotDwellMs(self) -> int:  # noqa: N802
        return int(self._owner.config["spatial_rules"].get("hotspot_dwell_ms", 140))

    @Property(int, notify=schedulesChanged)
    def hotspotMaxSpeedPxS(self) -> int:  # noqa: N802
        return int(self._owner.config["spatial_rules"].get("hotspot_max_speed_px_s", 280))

    @Property(int, notify=schedulesChanged)
    def hotspotFadeOutDelayMs(self) -> int:  # noqa: N802
        return int(self._owner.config["spatial_rules"].get("hotspot_fade_out_delay_ms", 650))

    @Property(bool, notify=schedulesChanged)
    def disableHotspotsInFullscreen(self) -> bool:  # noqa: N802
        return bool(self._owner.config["spatial_rules"].get("disable_hotspots_in_fullscreen", True))

    @Property(bool, notify=schedulesChanged)
    def allowWidgetsOverFullscreen(self) -> bool:  # noqa: N802
        return bool(self._owner.config["spatial_rules"].get("allow_widgets_over_fullscreen", True))

    @Slot(str, bool, str, str, str)
    def updateSchedule(
        self, widget_id: str, enabled: bool, start: str, end: str, weekdays_csv: str = ""
    ) -> None:  # noqa: N802
        weekdays: list[int] | None = None
        if weekdays_csv.strip():
            weekdays = [int(x.strip()) for x in weekdays_csv.split(",") if x.strip().isdigit()]
        self._owner.update_schedule(widget_id, enabled=enabled, start=start, end=end, weekdays=weekdays)

    @Slot(str, int)
    def toggleScheduleWeekday(self, widget_id: str, weekday: int) -> None:  # noqa: N802
        self._owner.toggle_schedule_weekday(widget_id, weekday)

    @Slot(str, "QVariant")
    def setSpatialRule(self, key: str, value: Any) -> None:  # noqa: N802
        self._owner.update_spatial_rule(key, value)

    @Slot()
    def saveSchedulesAndSpatial(self) -> None:  # noqa: N802
        self._owner.schedule_save(
            changed_sections=["schedules", "spatial_rules"],
            message="Behavior & schedules saved",
            immediate=True,
        )

    # -- Tab 3: Global Keybinds --------------------------------------------

    @Property("QVariantList", notify=keybindsChanged)
    def keybindsList(self) -> list[dict[str, str]]:  # noqa: N802
        return self._owner.get_keybinds_list()

    @Slot(str, str)
    def updateKeybind(self, action_id: str, key_sequence: str) -> None:  # noqa: N802
        self._owner.update_keybind(action_id, key_sequence)

    @Slot()
    def resetKeybindsToDefaults(self) -> None:  # noqa: N802
        self._owner.reset_keybinds_defaults()

    @Slot()
    def saveKeybinds(self) -> None:  # noqa: N802
        self._owner.schedule_save(
            changed_sections=["keybinds"],
            message="Shortcuts saved",
            immediate=True,
        )

    # -- Tab 4: Accounts & Vault -------------------------------------------

    @Property(str, notify=accountsChanged)
    def animeSiteBaseUrl(self) -> str:  # noqa: N802
        return str(self._owner.config.get("anime_site_base_url", ""))

    @Property("QVariantList", notify=accountsChanged)
    def accountStatusList(self) -> list[dict[str, Any]]:  # noqa: N802
        return self._owner.get_account_status_list()

    @Property(bool, notify=accountsChanged)
    def malConfigured(self) -> bool:  # noqa: N802
        return bool(self._owner.account_statuses.get("mal", {}).get("configured", False))

    @Property(bool, notify=accountsChanged)
    def osuConfigured(self) -> bool:  # noqa: N802
        return bool(self._owner.account_statuses.get("osu", {}).get("configured", False))

    @Property(bool, notify=accountsChanged)
    def steamConfigured(self) -> bool:  # noqa: N802
        return bool(self._owner.account_statuses.get("steam", {}).get("configured", False))

    @Property(bool, notify=accountsChanged)
    def ctraderConfigured(self) -> bool:  # noqa: N802
        return bool(self._owner.account_statuses.get("ctrader", {}).get("configured", False))

    @Property(bool, notify=accountsChanged)
    def mailboxConfigured(self) -> bool:  # noqa: N802
        return bool(self._owner.account_statuses.get("mailbox:primary", {}).get("configured", False))

    @Property(str, notify=accountsChanged)
    def osuUsername(self) -> str:  # noqa: N802
        return str(self._owner.account_statuses.get("osu", {}).get("label_value", ""))

    @Property(str, notify=accountsChanged)
    def steamId64(self) -> str:  # noqa: N802
        return str(self._owner.account_statuses.get("steam", {}).get("label_value", ""))

    @Property(str, notify=accountsChanged)
    def ctraderAccountId(self) -> str:  # noqa: N802
        return str(self._owner.account_statuses.get("ctrader", {}).get("label_value", ""))

    @Property(str, notify=accountsChanged)
    def mailboxEmail(self) -> str:  # noqa: N802
        return str(self._owner.account_statuses.get("mailbox:primary", {}).get("label_value", ""))

    @Slot(str)
    def saveAnimeSiteUrl(self, url: str) -> None:  # noqa: N802
        self._owner.config["anime_site_base_url"] = url.strip()
        self._owner.config = validate_and_normalize_config(self._owner.config)
        self.accountsChanged.emit()
        self._owner.schedule_save(
            changed_sections=["anime_site_base_url"],
            message="Anime streaming site URL saved",
        )

    @Slot(str, str, str)
    def saveMalCredentials(self, client_id: str, access_token: str, refresh_token: str) -> None:  # noqa: N802
        self._owner.schedule_task(
            self._owner.save_credentials(
                "mal",
                {
                    "client_id": client_id,
                    "access_token": access_token,
                    "refresh_token": refresh_token,
                },
            )
        )

    @Slot(str, str, str, str)
    def saveMalCredentialsWithUser(
        self, client_id: str, username: str, access_token: str, refresh_token: str
    ) -> None:  # noqa: N802
        self._owner.schedule_task(
            self._owner.save_credentials(
                "mal",
                {
                    "client_id": client_id,
                    "username": username,
                    "access_token": access_token,
                    "refresh_token": refresh_token,
                },
            )
        )

    @Slot(str, str)
    def saveGoogleCredentials(self, client_id: str, client_secret: str) -> None:  # noqa: N802
        self._owner.schedule_task(
            self._owner.save_credentials(
                "google",
                {
                    "client_id": client_id,
                    "client_secret": client_secret,
                },
            )
        )

    @Slot(str, str, str)
    def saveOsuCredentials(self, client_id: str, client_secret: str, username: str) -> None:  # noqa: N802
        self._owner.schedule_task(
            self._owner.save_credentials(
                "osu",
                {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "username": username,
                },
            )
        )

    @Slot(str, str)
    def saveSteamCredentials(self, api_key: str, steam_id64: str) -> None:  # noqa: N802
        self._owner.schedule_task(
            self._owner.save_credentials(
                "steam",
                {"api_key": api_key, "steam_id64": steam_id64},
            )
        )

    @Slot(str, str, str, str)
    def saveCtraderCredentials(
        self, client_id: str, client_secret: str, access_token: str, account_id: str
    ) -> None:  # noqa: N802
        self._owner.schedule_task(
            self._owner.save_credentials(
                "ctrader",
                {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "access_token": access_token,
                    "account_id": account_id,
                },
            )
        )

    @Slot(str, str, str, str)
    def saveMailboxCredentials(
        self, email: str, imap_host: str, imap_port: str, password: str
    ) -> None:  # noqa: N802
        self._owner.schedule_task(
            self._owner.save_credentials(
                "mailbox:primary",
                {
                    "email": email,
                    "imap_host": imap_host,
                    "imap_port": imap_port or "993",
                    "password": password,
                },
            )
        )

    @Slot(str)
    def clearAccountSecrets(self, service: str) -> None:  # noqa: N802
        self._owner.schedule_task(self._owner.clear_credentials(service))

    @Slot(str)
    def testVaultConnection(self, service: str) -> None:  # noqa: N802
        self._owner.schedule_task(self._owner.test_vault_connection(service))

    @Slot()
    def refreshAccountStatuses(self) -> None:  # noqa: N802
        self._owner.schedule_task(self._owner.refresh_account_statuses())

    # -- Widget-specific Settings (osu! Preview Volume & Market Watchlist) --

    @Property(float, notify=configChanged)
    def osuPreviewVolume(self) -> float:  # noqa: N802
        return float(self._owner.config.get("osu", {}).get("preview_volume", 0.45))

    @Slot(float)
    def setOsuPreviewVolume(self, volume: float) -> None:  # noqa: N802
        self._owner.update_osu_preview_volume(volume)

    @Property(str, notify=configChanged)
    def musicColorMode(self) -> str:  # noqa: N802
        return str(self._owner.config.get("music", {}).get("color_mode", "kde"))

    @Slot(str)
    def setMusicColorMode(self, mode: str) -> None:  # noqa: N802
        self._owner.update_music_color_mode(mode)

    @Property(str, notify=configChanged)
    def marketDataSource(self) -> str:  # noqa: N802
        return str(self._owner.config.get("market", {}).get("data_source", "tradingview"))

    @Property(str, notify=configChanged)
    def marketWatchlistCsv(self) -> str:  # noqa: N802
        wl = self._owner.config.get("market", {}).get("watchlist", [])
        return ", ".join(str(s) for s in wl)

    @Slot(str)
    def setMarketDataSource(self, source: str) -> None:  # noqa: N802
        self._owner.update_market_param("data_source", source)

    @Slot(str)
    def saveMarketWatchlist(self, csv_symbols: str) -> None:  # noqa: N802
        self._owner.update_market_param("watchlist", csv_symbols)

    # -- Audio Input & Output Devices (PipeWire / wpctl) -------------------

    @Property("QVariantList", notify=audioChanged)
    def audioOutputs(self) -> list[dict[str, Any]]:  # noqa: N802
        return self._owner.get_audio_outputs_list()

    @Property("QVariantList", notify=audioChanged)
    def audioInputs(self) -> list[dict[str, Any]]:  # noqa: N802
        return self._owner.get_audio_inputs_list()

    @Property(str, notify=audioChanged)
    def activeAudioOutputName(self) -> str:  # noqa: N802
        return self._owner.get_active_audio_output_name()

    @Property(str, notify=audioChanged)
    def activeAudioInputName(self) -> str:  # noqa: N802
        return self._owner.get_active_audio_input_name()

    @Slot()
    def refreshAudioDevices(self) -> None:  # noqa: N802
        self._owner.schedule_refresh_audio_devices()

    @Slot(int, str)
    def selectAudioOutput(self, node_id: int, device_name: str = "") -> None:  # noqa: N802
        self._owner.schedule_task(self._owner.select_audio_output(int(node_id), str(device_name)))

    @Slot(int, str)
    def selectAudioInput(self, node_id: int, device_name: str = "") -> None:  # noqa: N802
        self._owner.schedule_task(self._owner.select_audio_input(int(node_id), str(device_name)))

    # -- Tab 5: AI Companion (07) ------------------------------------------

    @Property(bool, notify=aiConfigChanged)
    def aiFeaturesEnabled(self) -> bool:  # noqa: N802
        return is_ai_features_enabled(self._owner.config)

    @Property(str, notify=aiConfigChanged)
    def aiTier(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"].get("ai_tier", "strong_hybrid"))

    @Property(bool, notify=aiConfigChanged)
    def cloudOffloadEnabled(self) -> bool:  # noqa: N802
        return bool(self._owner.config["ai_companion"].get("cloud_offload_enabled", True))

    @Property(str, notify=aiConfigChanged)
    def aiRuntimeStatusText(self) -> str:  # noqa: N802
        if not is_ai_features_enabled(self._owner.config):
            return "Disabled (Zero RAM/VRAM Footprint)"
        if bool(self._owner.config["ai_companion"].get("cloud_offload_enabled", True)):
            return "Active (Local + Cloud Offload)"
        return "Active (100% Local)"

    @Slot(bool)
    def setAiFeaturesEnabled(self, enabled: bool) -> None:  # noqa: N802
        self._owner.set_ai_features_enabled(bool(enabled))

    @Property(str, notify=aiConfigChanged)
    def memoryBrainPath(self) -> str:  # noqa: N802
        ai = self._owner.config["ai_companion"]
        return str(ai.get("memory_brain_path") or ai.get("obsidian_vault_path", ""))

    @Property(bool, notify=aiConfigChanged)
    def memoryBrainExists(self) -> bool:  # noqa: N802
        return _expand_path_exists(self.memoryBrainPath)

    @Property(str, notify=aiConfigChanged)
    def memoryBrainStatsText(self) -> str:  # noqa: N802
        return self._owner.get_memory_brain_stats_text()

    @Property(str, notify=aiConfigChanged)
    def obsidianVaultPath(self) -> str:  # noqa: N802
        return self.memoryBrainPath

    @Property(bool, notify=aiConfigChanged)
    def obsidianVaultExists(self) -> bool:  # noqa: N802
        return self.memoryBrainExists

    @Property(str, notify=aiConfigChanged)
    def aiModelFamily(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"].get("model_family", "qwen3.5"))

    @Property(str, notify=aiConfigChanged)
    def aiTtsBackend(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"].get("tts_backend", "qwen3_tts"))

    @Property(str, notify=aiConfigChanged)
    def aiVoiceEn(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"].get("voice_en", "af_heart"))

    @Property(str, notify=aiConfigChanged)
    def aiVoiceFr(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"].get("voice_fr", "ff_siwis"))

    @Property(float, notify=aiConfigChanged)
    def aiVoiceSpeed(self) -> float:  # noqa: N802
        return float(self._owner.config["ai_companion"].get("voice_speed", 1.0))

    @Property("QVariantList", notify=aiConfigChanged)
    def aiVoiceEnChoices(self) -> list[str]:  # noqa: N802
        return [
            "starry_neko",
            "starry_playful",
            "starry_warm",
            "starry_uk",
            "af_heart",
            "af_bella",
            "af_sky",
            "af_nova",
            "af_aoede",
            "bf_lily",
            "bf_emma",
            "am_adam",
        ]

    @Slot(str)
    def setAiModelFamily(self, family: str) -> None:  # noqa: N802
        self._owner.set_ai_model_family(family)

    @Slot()
    def testAiVoice(self) -> None:  # noqa: N802
        self._owner.schedule_task(self._owner.trigger_ai_test_voice())

    @Slot(str)
    def openExternalUrl(self, url: str) -> None:  # noqa: N802
        self._owner.open_external_url(url)

    @Slot()
    def openMemoryBrainFolder(self) -> None:  # noqa: N802
        self._owner.open_memory_brain_folder()

    @Property(str, notify=aiConfigChanged)
    def model15bPath(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"]["model_1_5b_path"])

    @Property(bool, notify=aiConfigChanged)
    def model15bExists(self) -> bool:  # noqa: N802
        return _expand_path_exists(self.model15bPath)

    @Property(str, notify=aiConfigChanged)
    def model3bPath(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"]["model_3b_path"])

    @Property(bool, notify=aiConfigChanged)
    def model3bExists(self) -> bool:  # noqa: N802
        return _expand_path_exists(self.model3bPath)

    @Property(str, notify=aiConfigChanged)
    def model14bPath(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"]["model_14b_path"])

    @Property(bool, notify=aiConfigChanged)
    def model14bExists(self) -> bool:  # noqa: N802
        return _expand_path_exists(self.model14bPath)

    @Property(bool, notify=aiConfigChanged)
    def shmHotswapEnabled(self) -> bool:  # noqa: N802
        return bool(self._owner.config["ai_companion"]["shm_hotswap_enabled"])

    @Property(str, notify=aiConfigChanged)
    def agyCliTemplate(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"]["agy_cli_template"])

    @Property(bool, notify=aiConfigChanged)
    def agyCliAvailable(self) -> bool:  # noqa: N802
        return shutil.which("agy") is not None

    @Property(str, notify=aiConfigChanged)
    def voiceInputMode(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"]["voice_input_mode"])

    @Property(bool, notify=aiConfigChanged)
    def discordVirtualMic(self) -> bool:  # noqa: N802
        return bool(self._owner.config["ai_companion"]["discord_virtual_mic"])

    @Property(bool, notify=aiConfigChanged)
    def discordVcListen(self) -> bool:  # noqa: N802
        return bool(self._owner.config["ai_companion"].get("discord_vc_listen", False))

    @Property(str, notify=aiConfigChanged)
    def avatarPack(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"]["avatar_pack"])

    @Property("QVariantList", notify=aiConfigChanged)
    def avatarPacksAvailable(self) -> list[str]:  # noqa: N802
        return self._owner.list_avatar_packs()

    @Slot(str, "QVariant")
    def setAiParam(self, key: str, value: Any) -> None:  # noqa: N802
        self._owner.update_ai_param(key, value)

    @Slot()
    def verifyAiPaths(self) -> None:  # noqa: N802
        self.aiConfigChanged.emit()
        self._owner.set_status_message("Verified AI model & Memory Brain paths")

    @Slot()
    def saveAiCompanionConfig(self) -> None:  # noqa: N802
        self._owner.schedule_save(
            changed_sections=["ai_companion"],
            message="AI Companion settings saved",
            immediate=True,
        )

    # -- Tab 6: System Diagnostics -----------------------------------------

    @Property(bool, notify=diagnosticsChanged)
    def kwinScriptInstalled(self) -> bool:  # noqa: N802
        return bool(self._owner.diagnostics.get("kwin_script_installed", False))

    @Property(int, notify=diagnosticsChanged)
    def kwinWindowCount(self) -> int:  # noqa: N802
        return int(self._owner.diagnostics.get("kwin_window_count", 0))

    @Property(bool, notify=diagnosticsChanged)
    def kwinFullscreenActive(self) -> bool:  # noqa: N802
        return bool(self._owner.diagnostics.get("kwin_fullscreen_active", False))

    @Property(str, notify=diagnosticsChanged)
    def kwinActiveAppClass(self) -> str:  # noqa: N802
        return str(self._owner.diagnostics.get("kwin_active_app_class", ""))

    @Property(bool, notify=diagnosticsChanged)
    def shaderCompiledExists(self) -> bool:  # noqa: N802
        return bool(self._owner.diagnostics.get("shader_compiled_exists", False))

    @Property(int, notify=diagnosticsChanged)
    def shaderCompiledBytes(self) -> int:  # noqa: N802
        return int(self._owner.diagnostics.get("shader_compiled_bytes", 0))

    @Property(bool, notify=diagnosticsChanged)
    def shaderSourceExists(self) -> bool:  # noqa: N802
        return bool(self._owner.diagnostics.get("shader_source_exists", False))

    @Property(str, notify=diagnosticsChanged)
    def shaderModeLabel(self) -> str:  # noqa: N802
        return str(self._owner.diagnostics.get("shader_mode_label", "Wallpaper GLSL"))

    @Property(bool, notify=diagnosticsChanged)
    def pipewireAvailable(self) -> bool:  # noqa: N802
        return bool(self._owner.diagnostics.get("pipewire_available", False))

    @Property("QVariantList", notify=diagnosticsChanged)
    def pipewireSinks(self) -> list[str]:  # noqa: N802
        return list(self._owner.diagnostics.get("pipewire_sinks", []))

    @Property(str, notify=diagnosticsChanged)
    def pipewireSummary(self) -> str:  # noqa: N802
        return str(self._owner.diagnostics.get("pipewire_summary", ""))

    @Property(bool, notify=diagnosticsChanged)
    def ipcBusRunning(self) -> bool:  # noqa: N802
        return bool(self._owner.diagnostics.get("ipc_bus_running", False))

    @Property(str, notify=diagnosticsChanged)
    def ipcSocketPath(self) -> str:  # noqa: N802
        return str(self._owner.diagnostics.get("ipc_socket_path", ""))

    @Property(int, notify=diagnosticsChanged)
    def loadedPluginCount(self) -> int:  # noqa: N802
        return int(self._owner.diagnostics.get("loaded_plugin_count", 0))

    @Property("QVariantList", notify=diagnosticsChanged)
    def loadedPluginIds(self) -> list[str]:  # noqa: N802
        return list(self._owner.diagnostics.get("loaded_plugin_ids", []))

    @Property(str, notify=diagnosticsChanged)
    def lastExportPath(self) -> str:  # noqa: N802
        return self._owner.last_export_path

    @Property(str, notify=statusMessageChanged)
    def statusMessage(self) -> str:  # noqa: N802
        return self._owner.status_message

    @Slot()
    def refreshDiagnostics(self) -> None:  # noqa: N802
        self._owner.schedule_refresh_diagnostics()

    @Slot()
    def reloadKwinTracker(self) -> None:  # noqa: N802
        self._owner.schedule_task(self._owner.reload_kwin_tracker())

    @Slot()
    def exportDiagnosticsLog(self) -> None:  # noqa: N802
        path = self._owner.export_diagnostics_log()
        self._owner.set_status_message(f"Exported report to {path.name}")

    # -- Custom Themes, External Widget Packages & Setup Wizard ------------

    @Property("QVariantList", notify=configChanged)
    def customThemes(self) -> list[dict[str, Any]]:  # noqa: N802
        return [t.to_ui_dict() for t in self._owner.theme_registry.list_themes()]

    @Property(str, notify=configChanged)
    def activeCustomThemeId(self) -> str:  # noqa: N802
        return str(self._owner.config.get("appearance", {}).get("custom_theme_id", ""))

    @Property("QVariantList", notify=configChanged)
    def installedWidgetPackages(self) -> list[dict[str, Any]]:  # noqa: N802
        return [p.to_ui_dict() for p in self._owner.package_manager.list_installed()]

    @Property(str, notify=configChanged)
    def layoutPreset(self) -> str:  # noqa: N802
        return str(self._owner.config.get("layout_preset", "dev"))

    @Slot(str, str)
    def saveCurrentAsCustomTheme(self, name: str, description: str = "") -> None:  # noqa: N802
        self._owner.save_current_as_custom_theme(name, description)

    @Slot(str)
    def applyCustomTheme(self, theme_id: str) -> None:  # noqa: N802
        self._owner.apply_custom_theme(theme_id)

    @Slot(str)
    def deleteCustomTheme(self, theme_id: str) -> None:  # noqa: N802
        self._owner.delete_custom_theme(theme_id)

    @Slot(str)
    def exportCustomTheme(self, theme_id: str) -> None:  # noqa: N802
        self._owner.export_custom_theme(theme_id)

    @Slot(str, bool)
    def importCustomTheme(self, archive_path: str, trust_code: bool = False) -> None:  # noqa: N802
        self._owner.import_custom_theme(archive_path, trust_code=bool(trust_code))

    @Slot(str)
    def applyLayoutPreset(self, preset_id: str) -> None:  # noqa: N802
        self._owner.apply_layout_preset(preset_id)

    @Slot(str)
    def installWidgetPackage(self, archive_path: str) -> None:  # noqa: N802
        self._owner.install_widget_package(archive_path)

    @Slot(str)
    def uninstallWidgetPackage(self, package_id: str) -> None:  # noqa: N802
        self._owner.uninstall_widget_package(package_id)

    @Slot()
    def openSetupWizard(self) -> None:  # noqa: N802
        self._owner.schedule_task(
            self._owner.daemon.ipc_bus.publish("open_setup_wizard", {"source": self._owner.WIDGET_ID})
        )

    @Slot()
    def saveAllConfig(self) -> None:  # noqa: N802
        self._owner.schedule_save(
            changed_sections=[
                "appearance",
                "enabled_widgets",
                "widget_anchors",
                "schedules",
                "spatial_rules",
                "keybinds",
                "anime_site_base_url",
                "osu",
                "music",
                "audio",
                "market",
                "ai_companion",
            ],
            message="All settings saved",
            immediate=True,
        )

    @Property(bool, notify=accountsChanged)
    def googleSignedIn(self) -> bool:  # noqa: N802
        st = self._owner.account_statuses.get("google", {})
        return bool(st.get("configured", False))

    @Property(str, notify=accountsChanged)
    def googleEmail(self) -> str:  # noqa: N802
        st = self._owner.account_statuses.get("google", {})
        return str(st.get("label_value", "") or "")

    @Slot()
    def signInWithGoogle(self) -> None:  # noqa: N802
        self._owner.schedule_task(self._owner.launch_google_sign_in())

    @Slot(str, str)
    def signInWithGoogleWithKeys(self, client_id: str, client_secret: str) -> None:  # noqa: N802
        self._owner.schedule_task(
            self._owner.launch_google_sign_in(client_id=client_id, client_secret=client_secret)
        )

    @Slot()
    def signOutGoogle(self) -> None:  # noqa: N802
        self._owner.schedule_task(self._owner.sign_out_google())

    @Slot()
    def closeHub(self) -> None:  # noqa: N802
        self.hubCloseRequested.emit()
        self._owner.schedule_task(
            self._owner.daemon.ipc_bus.push_layout_cmd(
                self._owner.widget_id, mode="hidden", reason="user_close"
            )
        )


class SettingsHubService(BaseWidgetService):
    """Backend service for Widget 09 (Settings, Schedules & Keybinds Hub)."""

    VAULT_SERVICES: dict[str, tuple[str, tuple[str, ...], str | None]] = {
        "mal": ("MyAnimeList", ("client_id", "username", "access_token", "refresh_token"), "username"),
        "google": ("Google (Gmail & YouTube)", ("client_id", "client_secret", "email", "access_token"), "email"),
        "osu": ("osu!", ("client_id", "client_secret", "username"), "username"),
        "steam": ("Steam", ("api_key", "steam_id64"), "steam_id64"),
        "ctrader": (
            "cTrader",
            ("client_id", "client_secret", "access_token", "account_id"),
            "account_id",
        ),
        "mailbox:primary": (
            "Email (IMAP)",
            ("email", "imap_host", "imap_port", "password"),
            "email",
        ),
    }

    VAULT_SHORT_LABELS: dict[str, str] = {
        "mal": "MyAnimeList",
        "google": "Google",
        "osu": "osu!",
        "steam": "Steam",
        "ctrader": "cTrader",
        "mailbox:primary": "Email",
    }

    def __init__(
        self,
        widget_id: str,
        daemon: "CoreDaemon",
        *,
        config_path: Path | None = None,
        enable_tray: bool = True,
    ) -> None:
        super().__init__(widget_id=widget_id, daemon=daemon)
        self.store = ConfigStore(daemon=daemon, config_path=config_path)
        self.config: dict[str, Any] = self.store.load()
        self.theme_registry = ThemeRegistry()
        self.package_manager = WidgetPackageManager()
        self.bubble_preview: dict[str, Any] = self._compute_bubble_preview()
        self.account_statuses: dict[str, dict[str, Any]] = {
            svc: {
                "service": svc,
                "label": meta[0],
                "short_label": self.VAULT_SHORT_LABELS.get(svc, meta[0]),
                "configured": False,
                "status_pill": "Not Set",
                "present_keys": [],
                "label_value": "",
            }
            for svc, meta in self.VAULT_SERVICES.items()
        }
        self.diagnostics: dict[str, Any] = {}
        self.audio_outputs: list[dict[str, Any]] = []
        self.audio_inputs: list[dict[str, Any]] = []
        self.last_export_path: str = ""
        self.status_message: str = "Ready"
        self.kwin_glass_active: bool = False
        self.kwin_glass_version: str = ""
        self._kwin_glass_client: Any = None
        self._enable_tray = bool(enable_tray)
        self._tray = TrayMenuController(
            on_open_settings=self._tray_open_settings,
            on_toggle_all=self._tray_toggle_all,
            on_toggle_widget=self._tray_toggle_widget,
            on_reload_kwin=self._tray_reload_kwin,
            on_restart=self._tray_restart,
            on_quit=self._tray_quit_fallback,
            get_widget_states=self._tray_get_widget_states,
        )
        self._unsubscribers: list[Callable[[], None]] = []
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        # Debounced & serialized persistence to eliminate rapid-drag disk races
        self._save_debounce_seconds: float = 0.18
        self._save_debounce_task: asyncio.Task[Any] | None = None
        self._save_lock: asyncio.Lock | None = None
        self._save_lock_loop: asyncio.AbstractEventLoop | None = None
        self._pending_save_sections: set[str] = set()
        self._pending_save_message: str = "Settings saved"
        self._live_broadcast_task: asyncio.Task[Any] | None = None
        self._live_broadcast_sections: set[str] = set()
        self._last_broadcast_ts: float = 0.0
        self._inflight_actions: set[str] = set()
        self._action_cooldowns: dict[str, float] = {}
        self.bridge = SettingsService(self)
        self.refresh_diagnostics(probe_pipewire=False)

    def get_qml_context_objects(self) -> dict[str, Any]:
        return {"SettingsService": self.bridge}

    def set_kwin_glass_client(self, client: Any) -> None:
        self._kwin_glass_client = client

    def set_kwin_glass_status(self, active: bool, version: str = "") -> None:
        flag = bool(active)
        ver = str(version or "")
        if flag != self.kwin_glass_active or ver != self.kwin_glass_version:
            self.kwin_glass_active = flag
            self.kwin_glass_version = ver
            self.bridge.diagnosticsChanged.emit()

    # -- Lifecycle ---------------------------------------------------------

    async def start(self) -> None:
        self.config = self.store.load()
        self.store._apply_to_daemon(self.config)
        self.bubble_preview = self._compute_bubble_preview()

        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("config_updated", self._on_external_config_updated)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("kwin_windows_updated", self._on_kwin_updated)
        )

        if self._enable_tray:
            self._tray.setup()

        await self.refresh_account_statuses()
        await self.refresh_diagnostics_async()
        self._emit_all_changed()

    async def stop(self) -> None:
        await self.flush_pending_saves()
        for unsub in self._unsubscribers:
            with contextlib.suppress(Exception):
                unsub()
        self._unsubscribers.clear()

        if self._live_broadcast_task is not None and not self._live_broadcast_task.done():
            self._live_broadcast_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._live_broadcast_task
        self._live_broadcast_task = None

        for task in list(self._pending_tasks):
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        self._pending_tasks.clear()
        self._tray.teardown()

    async def handle_action(self, action: str, args: dict[str, Any]) -> dict[str, Any]:
        if action == "get_config":
            return {"ok": True, "config": copy.deepcopy(self.config)}
        if action == "save_config":
            new_cfg = args.get("config")
            if not isinstance(new_cfg, dict):
                return {"ok": False, "error": "invalid_config_payload"}
            saved = await self.save_config(
                new_cfg,
                reject_secrets=bool(args.get("reject_secrets", False)),
                changed_sections=args.get("changed_sections"),
            )
            return {"ok": True, "config": saved}
        if action == "set_secret":
            svc = str(args.get("service", "")).strip()
            creds = args.get("credentials")
            if not svc or not isinstance(creds, dict):
                return {"ok": False, "error": "invalid_secret_payload"}
            await self.save_credentials(svc, creds)
            return {"ok": True, "service": svc}
        if action == "get_diagnostics":
            self.refresh_diagnostics()
            return {"ok": True, "diagnostics": dict(self.diagnostics)}
        if action == "export_diagnostics":
            target = args.get("path")
            out_path = self.export_diagnostics_log(Path(target) if target else None)
            return {"ok": True, "path": str(out_path)}
        if action == "reload_kwin_tracker":
            ok = await self.reload_kwin_tracker()
            return {"ok": ok}
        if action == "toggle_all_widgets":
            await self.daemon.ipc_bus.publish(
                "toggle_all_widgets", {"source": self.widget_id}
            )
            return {"ok": True}
        if action == "list_audio_devices":
            await self.refresh_audio_devices_async()
            return {
                "ok": True,
                "outputs": self.get_audio_outputs_list(),
                "inputs": self.get_audio_inputs_list(),
                "active_output": self.get_active_audio_output_name(),
                "active_input": self.get_active_audio_input_name(),
            }
        if action == "select_audio_output":
            ok = await self.select_audio_output(
                int(args.get("id", 0)),
                str(args.get("name", "")),
            )
            return {"ok": ok, "active_output": self.get_active_audio_output_name()}
        if action == "select_audio_input":
            ok = await self.select_audio_input(
                int(args.get("id", 0)),
                str(args.get("name", "")),
            )
            return {"ok": ok, "active_input": self.get_active_audio_input_name()}
        return await super().handle_action(action, args)

    # -- Helpers & Task Scheduling -----------------------------------------

    def schedule_task(self, coro: Awaitable[Any]) -> None:
        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(coro)  # type: ignore[arg-type]
            self._pending_tasks.add(task)
            task.add_done_callback(self._pending_tasks.discard)
        except RuntimeError:
            if asyncio.iscoroutine(coro):
                coro.close()

    def _get_save_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._save_lock is None or self._save_lock_loop is not loop:
            self._save_lock = asyncio.Lock()
            self._save_lock_loop = loop
        return self._save_lock

    def _schedule_live_broadcast(self, changed_sections: list[str] | None) -> None:
        """Throttle live IPC config_updated broadcasts during rapid drags (~25 fps)."""
        if changed_sections:
            self._live_broadcast_sections.update(changed_sections)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._live_broadcast_task is not None and not self._live_broadcast_task.done():
            return

        async def _broadcast_soon() -> None:
            try:
                elapsed = time.monotonic() - self._last_broadcast_ts
                delay = max(0.0, 0.04 - elapsed)
                if delay > 0.0:
                    await asyncio.sleep(delay)
                sections = sorted(self._live_broadcast_sections)
                self._live_broadcast_sections.clear()
                snapshot = copy.deepcopy(self.config)
                self.store._apply_to_daemon(snapshot)
                self._last_broadcast_ts = time.monotonic()
                await self.daemon.ipc_bus.publish(
                    "config_updated",
                    {
                        "source": self.widget_id,
                        "config": snapshot,
                        "changed_sections": sections,
                    },
                )
            except asyncio.CancelledError:
                return
            except Exception:
                logger.debug("Live config broadcast skipped", exc_info=True)

        task = loop.create_task(_broadcast_soon())
        self._live_broadcast_task = task
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)

    def schedule_save(
        self,
        *,
        changed_sections: list[str] | None = None,
        message: str = "Settings saved",
        immediate: bool = False,
    ) -> None:
        """Coalesce & debounce disk saves so fast slider drags never race config.json.tmp."""
        if changed_sections:
            self._pending_save_sections.update(changed_sections)
        else:
            self._pending_save_sections.add("all")
        self._pending_save_message = message

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self.config = self.store.save_sync(self.config)
            self._pending_save_sections.clear()
            self.set_status_message(message)
            return

        if not immediate:
            self._schedule_live_broadcast(changed_sections)

        if self._save_debounce_task is not None and not self._save_debounce_task.done():
            self._save_debounce_task.cancel()

        async def _debounced_commit() -> None:
            try:
                if not immediate and self._save_debounce_seconds > 0:
                    await asyncio.sleep(self._save_debounce_seconds)
                sections = sorted(s for s in self._pending_save_sections if s != "all")
                msg = self._pending_save_message
                self._pending_save_sections.clear()
                await self.save_config(
                    copy.deepcopy(self.config),
                    changed_sections=sections or None,
                    emit_signals=False,
                )
                self.set_status_message(msg)
            except asyncio.CancelledError:
                return
            except Exception:
                logger.warning("Debounced config save failed", exc_info=True)
                self.set_status_message("Failed saving settings")

        task = loop.create_task(_debounced_commit())
        self._save_debounce_task = task
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)

    async def flush_pending_saves(self) -> None:
        """Flush any queued debounced save immediately before shutdown or verification."""
        if self._save_debounce_task is not None and not self._save_debounce_task.done():
            self._save_debounce_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._save_debounce_task
        self._save_debounce_task = None
        if self._pending_save_sections:
            sections = sorted(s for s in self._pending_save_sections if s != "all")
            msg = self._pending_save_message
            self._pending_save_sections.clear()
            await self.save_config(
                copy.deepcopy(self.config),
                changed_sections=sections or None,
                emit_signals=False,
            )
            self.set_status_message(msg)

    def set_status_message(self, msg: str) -> None:
        self.status_message = str(msg)
        self.bridge.statusMessageChanged.emit()

    def _emit_all_changed(self) -> None:
        self.bridge.configChanged.emit()
        self.bridge.previewChanged.emit()
        self.bridge.schedulesChanged.emit()
        self.bridge.keybindsChanged.emit()
        self.bridge.accountsChanged.emit()
        self.bridge.audioChanged.emit()
        self.bridge.aiConfigChanged.emit()
        self.bridge.diagnosticsChanged.emit()

    def _emit_for_sections(self, changed_sections: list[str] | None) -> None:
        if not changed_sections:
            self._emit_all_changed()
            return
        sec = set(changed_sections)
        if sec & {"appearance", "osu", "music", "market"}:
            self.bridge.configChanged.emit()
        if "appearance" in sec:
            self.bridge.previewChanged.emit()
        if sec & {"schedules", "spatial_rules", "enabled_widgets", "widget_anchors"}:
            self.bridge.schedulesChanged.emit()
        if "keybinds" in sec:
            self.bridge.keybindsChanged.emit()
        if "anime_site_base_url" in sec:
            self.bridge.accountsChanged.emit()
        if "audio" in sec:
            self.bridge.audioChanged.emit()
        if "ai_companion" in sec:
            self.bridge.aiConfigChanged.emit()

    async def _on_external_config_updated(self, _topic: str, payload: dict[str, Any]) -> None:
        if payload.get("source") == self.widget_id:
            return
        cfg = payload.get("config")
        if isinstance(cfg, dict):
            self.config = validate_and_normalize_config(cfg)
            self.bubble_preview = self._compute_bubble_preview()
            self._emit_all_changed()

    async def _on_kwin_updated(self, _topic: str, _payload: dict[str, Any]) -> None:
        """Update only KWin fields in-memory without spawning wpctl on every window switch."""
        self.diagnostics["kwin_window_count"] = len(getattr(self.daemon, "_window_rects", []))
        self.diagnostics["kwin_fullscreen_active"] = bool(
            getattr(self.daemon, "_fullscreen_active", False)
        )
        self.diagnostics["kwin_active_app_class"] = str(
            getattr(self.daemon, "_active_app_class", "")
        )
        self.bridge.diagnosticsChanged.emit()

    def _tray_open_settings(self) -> None:
        self.schedule_task(
            self.daemon.ipc_bus.publish("open_settings", {"source": self.widget_id})
        )

    def _tray_toggle_all(self) -> None:
        self.schedule_task(
            self.daemon.ipc_bus.publish("toggle_all_widgets", {"source": self.widget_id})
        )

    def _tray_toggle_widget(self, widget_id: str) -> None:
        self.schedule_task(
            self.daemon.ipc_bus.publish(
                "toggle_widget", {"widget_id": str(widget_id), "source": self.widget_id}
            )
        )

    def _tray_reload_kwin(self) -> None:
        self.schedule_task(self.reload_kwin_tracker())

    def _tray_restart(self) -> None:
        """Invoke the same KRunner `--restart` launcher outside our transient systemd cgroup."""
        launch_script = AppPaths.PROJECT_ROOT / "scripts" / "launch_smart_widgets.sh"
        if not launch_script.is_file():
            logger.warning("Restart script not found: %s", launch_script)
            return
        systemd_run = shutil.which("systemd-run")
        try:
            if systemd_run:
                unit_name = f"smart-widgets-restart-{int(time.time() * 1000)}"
                subprocess.Popen(
                    [
                        systemd_run,
                        "--user",
                        "--no-block",
                        "--collect",
                        "--unit",
                        unit_name,
                        str(launch_script),
                        "--restart",
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                subprocess.Popen(
                    [str(launch_script), "--restart"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            self.set_status_message("Restarting Shapeless...")
        except Exception:
            logger.exception("Failed spawning Shapeless restart command")

    def _tray_quit_fallback(self) -> None:
        try:
            from PySide6.QtCore import QCoreApplication

            app = QCoreApplication.instance()
            if app is not None:
                app.quit()
        except Exception:
            pass

    def _tray_get_widget_states(self) -> dict[str, dict[str, bool]]:
        en_map = self.config.get("enabled_widgets")
        if not isinstance(en_map, dict):
            en_map = {}
        out: dict[str, dict[str, bool]] = {}
        all_ids = dict.fromkeys([*WIDGET_LABELS.keys(), *self.daemon.plugins.keys()])
        for wid in all_ids:
            if wid == "09_settings_hub":
                continue
            out[wid] = {
                "enabled": bool(en_map.get(wid, True)),
                "visible": self.daemon.spatial_manager.is_widget_visible(wid),
            }
        return out

    # -- Tab 1: Appearance & Bubble Preview --------------------------------

    def _compute_bubble_preview(self) -> dict[str, Any]:
        override_hex = str(self.config.get("appearance", {}).get("accent_override_hex", "")).strip()
        rgb = _hex_to_rgb(override_hex) if override_hex else None
        if rgb is None:
            rgb = self.daemon.theme_tokens.snapshot.kde_accent_rgb
        return derive_user_bubble_colors(rgb)

    def update_appearance_param(self, key: str, value: Any) -> None:
        app_cfg = copy.deepcopy(self.config["appearance"])
        if key not in app_cfg:
            return

        default_presets = build_default_style_presets()
        default_glass_modes = build_default_glass_mode_presets()
        presets = app_cfg.get("style_presets")
        if not isinstance(presets, dict):
            presets = copy.deepcopy(default_presets)
        else:
            presets = copy.deepcopy(presets)
        glass_modes = app_cfg.get("glass_mode_presets")
        if not isinstance(glass_modes, dict):
            glass_modes = copy.deepcopy(default_glass_modes)
        else:
            glass_modes = copy.deepcopy(glass_modes)

        current_style = str(app_cfg.get("ui_style", "tactile_soft")).strip().lower()
        if current_style not in UI_STYLE_IDS:
            current_style = "tactile_soft"
        current_glass_light = bool(app_cfg.get("glass_light_mode", False))
        current_glass_key = "light" if current_glass_light else "dark"

        status_msg = "Appearance updated"
        if key == "ui_style":
            target_style = str(value or "tactile_soft").strip().lower()
            if target_style not in UI_STYLE_IDS:
                return
            if target_style == current_style:
                return
            # Persist current style tuning before switching
            saved_cur = dict(presets.get(current_style, default_presets[current_style]))
            for pkey in STYLE_PRESET_KEYS:
                if pkey in app_cfg:
                    saved_cur[pkey] = app_cfg[pkey]
            presets[current_style] = saved_cur
            if current_style == "glassy":
                glass_modes[current_glass_key] = dict(saved_cur)

            # Restore saved tuning for the target style
            if target_style == "glassy":
                target_preset = dict(default_glass_modes[current_glass_key])
                if isinstance(glass_modes.get(current_glass_key), dict):
                    target_preset.update(glass_modes[current_glass_key])
                elif isinstance(presets.get("glassy"), dict):
                    target_preset.update(presets["glassy"])
                glass_modes[current_glass_key] = dict(target_preset)
            else:
                target_preset = dict(default_presets[target_style])
                if isinstance(presets.get(target_style), dict):
                    target_preset.update(presets[target_style])
            presets[target_style] = target_preset

            app_cfg["ui_style"] = target_style
            for pkey in STYLE_PRESET_KEYS:
                app_cfg[pkey] = target_preset[pkey]
            app_cfg["style_presets"] = presets
            app_cfg["glass_mode_presets"] = glass_modes

            style_name = next(
                (m["name"] for m in UI_STYLE_METADATA if m["id"] == target_style),
                target_style,
            )
            status_msg = f"Switched style to {style_name}"
        elif key == "glass_light_mode":
            target_light = bool(value)
            target_gkey = "light" if target_light else "dark"
            if target_light == current_glass_light:
                return
            # Save current active Glassy profile before swapping Dark <-> Light Glass
            if current_style == "glassy":
                saved_glass = dict(glass_modes.get(current_glass_key, default_glass_modes[current_glass_key]))
                for pkey in STYLE_PRESET_KEYS:
                    if pkey in app_cfg:
                        saved_glass[pkey] = app_cfg[pkey]
                glass_modes[current_glass_key] = saved_glass

            target_preset = dict(default_glass_modes[target_gkey])
            if isinstance(glass_modes.get(target_gkey), dict):
                target_preset.update(glass_modes[target_gkey])
            glass_modes[target_gkey] = dict(target_preset)
            presets["glassy"] = dict(target_preset)
            app_cfg["glass_light_mode"] = target_light
            if current_style == "glassy":
                for pkey in STYLE_PRESET_KEYS:
                    app_cfg[pkey] = target_preset[pkey]
            app_cfg["style_presets"] = presets
            app_cfg["glass_mode_presets"] = glass_modes
            status_msg = "Switched to Light Glass profile" if target_light else "Switched to Dark Glass profile"
        else:
            app_cfg[key] = value
            if key == "wallpaper_radius_px":
                try:
                    w_rad = max(0, min(40, int(round(float(value)))))
                except (TypeError, ValueError):
                    w_rad = int(app_cfg.get("wallpaper_radius_px", 25))
                app_cfg["compact_radius_px"] = min(30, max(0, int(round(w_rad * 0.6))))
            if key in STYLE_PRESET_KEYS:
                cur_preset = dict(
                    default_glass_modes[current_glass_key]
                    if current_style == "glassy"
                    else default_presets[current_style]
                )
                if isinstance(presets.get(current_style), dict):
                    cur_preset.update(presets[current_style])
                cur_preset[key] = value
                if key == "wallpaper_radius_px":
                    cur_preset["compact_radius_px"] = app_cfg["compact_radius_px"]
                presets[current_style] = cur_preset
                if current_style == "glassy":
                    glass_modes[current_glass_key] = dict(cur_preset)
                app_cfg["style_presets"] = presets
                app_cfg["glass_mode_presets"] = glass_modes

        self.config["appearance"] = app_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bubble_preview = self._compute_bubble_preview()
        self.bridge.configChanged.emit()
        self.bridge.previewChanged.emit()
        if key == "wallpaper_mode":
            wm = bool(self.config["appearance"].get("wallpaper_mode", True))
            self.diagnostics["shader_mode_label"] = (
                "Wallpaper Refraction Shader" if wm else "Live Window Blur"
            )
            self.bridge.diagnosticsChanged.emit()
        self.schedule_save(
            changed_sections=["appearance"],
            message=status_msg,
            immediate=(key in ("ui_style", "glass_light_mode")),
        )

    def update_osu_preview_volume(self, volume: float) -> None:
        osu_cfg = dict(self.config.get("osu", {}))
        osu_cfg["preview_volume"] = max(0.0, min(1.0, float(volume)))
        self.config["osu"] = osu_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bridge.configChanged.emit()
        pct = int(round(self.config["osu"]["preview_volume"] * 100))
        self.schedule_save(
            changed_sections=["osu"],
            message=f"osu! preview volume: {pct}%",
        )

    def update_music_color_mode(self, mode: str) -> None:
        norm = str(mode or "kde").strip().lower()
        if norm not in ("kde", "album"):
            norm = "kde"
        music_cfg = dict(self.config.get("music", {}))
        music_cfg["color_mode"] = norm
        self.config["music"] = music_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bridge.configChanged.emit()
        label = "Album Art" if norm == "album" else "KDE Accent"
        self.schedule_save(
            changed_sections=["music"],
            message=f"Media colors set to {label}",
        )

    def update_market_param(self, key: str, value: Any) -> None:
        mkt_cfg = dict(self.config.get("market", {}))
        if key not in ("data_source", "watchlist"):
            return
        mkt_cfg[key] = value
        self.config["market"] = mkt_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bridge.configChanged.emit()
        self.schedule_save(
            changed_sections=["market"],
            message="Market settings updated",
        )

    def reset_appearance_defaults(self) -> None:
        app_cfg = copy.deepcopy(self.config["appearance"])
        active_style = str(app_cfg.get("ui_style", "tactile_soft")).strip().lower()
        if active_style not in UI_STYLE_IDS:
            active_style = "tactile_soft"
        default_presets = build_default_style_presets()
        default_glass_modes = build_default_glass_mode_presets()
        glass_key = "light" if bool(app_cfg.get("glass_light_mode", False)) else "dark"
        fresh_preset = copy.deepcopy(
            default_glass_modes[glass_key] if active_style == "glassy" else default_presets[active_style]
        )
        presets = copy.deepcopy(app_cfg.get("style_presets", default_presets))
        if not isinstance(presets, dict):
            presets = copy.deepcopy(default_presets)
        presets[active_style] = fresh_preset
        glass_modes = copy.deepcopy(app_cfg.get("glass_mode_presets", default_glass_modes))
        if not isinstance(glass_modes, dict):
            glass_modes = copy.deepcopy(default_glass_modes)
        if active_style == "glassy":
            glass_modes[glass_key] = copy.deepcopy(fresh_preset)

        for pkey in STYLE_PRESET_KEYS:
            app_cfg[pkey] = fresh_preset[pkey]
        app_cfg["scale_factor_override"] = 0.0
        app_cfg["style_presets"] = presets
        app_cfg["glass_mode_presets"] = glass_modes
        self.config["appearance"] = app_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bubble_preview = self._compute_bubble_preview()
        self.bridge.configChanged.emit()
        self.bridge.previewChanged.emit()
        style_name = next(
            (m["name"] for m in UI_STYLE_METADATA if m["id"] == active_style),
            active_style,
        )
        self.schedule_save(
            changed_sections=["appearance"],
            message=f"Reset {style_name} style to defaults",
            immediate=True,
        )

    # -- Custom Themes, Layout Presets & External Widget Packages ----------

    def save_current_as_custom_theme(self, name: str, description: str = "") -> dict[str, Any]:
        clean_name = str(name or "").strip()
        if not clean_name:
            self.set_status_message("Enter a name for the custom theme")
            return {"ok": False}
        app_cfg = self.config["appearance"]
        tokens = {k: app_cfg[k] for k in STYLE_PRESET_KEYS if k in app_cfg}
        saved = self.theme_registry.save_resource_theme(
            theme_id=clean_name,
            name=clean_name,
            base_style=str(app_cfg.get("ui_style", "glassy")),
            tokens=tokens,
            description=description,
        )
        self.config["appearance"]["custom_theme_id"] = saved.manifest.theme_id
        self.config = validate_and_normalize_config(self.config)
        self.bridge.configChanged.emit()
        self.schedule_save(
            changed_sections=["appearance"],
            message=f"Saved custom theme '{saved.manifest.name}'",
            immediate=True,
        )
        return {"ok": True, "theme_id": saved.manifest.theme_id}

    def apply_custom_theme(self, theme_id: str) -> dict[str, Any]:
        installed = self.theme_registry.get_theme(theme_id)
        if installed is None:
            self.set_status_message(f"Theme not found: {theme_id}")
            return {"ok": False}
        app_cfg = copy.deepcopy(self.config["appearance"])
        base = installed.manifest.base_style
        app_cfg["ui_style"] = base
        app_cfg["custom_theme_id"] = installed.manifest.theme_id
        for k, v in installed.manifest.tokens.items():
            if k in STYLE_PRESET_KEYS:
                app_cfg[k] = v
        self.config["appearance"] = app_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bubble_preview = self._compute_bubble_preview()
        self.bridge.configChanged.emit()
        self.bridge.previewChanged.emit()
        self.schedule_save(
            changed_sections=["appearance"],
            message=f"Applied theme '{installed.manifest.name}'",
            immediate=True,
        )
        return {"ok": True}

    def delete_custom_theme(self, theme_id: str) -> bool:
        ok = self.theme_registry.delete_theme(theme_id)
        if ok and self.config["appearance"].get("custom_theme_id") == theme_id:
            self.config["appearance"]["custom_theme_id"] = ""
            self.config = validate_and_normalize_config(self.config)
        self.bridge.configChanged.emit()
        self.set_status_message(f"Deleted theme '{theme_id}'" if ok else f"Theme '{theme_id}' not found")
        return ok

    def export_custom_theme(self, theme_id: str) -> str:
        try:
            out_dir = Path.home() / "Downloads"
            if not out_dir.is_dir():
                out_dir = AppPaths.user_data_dir() / "exports"
            out_path = self.theme_registry.export_theme(theme_id, out_dir)
            self.set_status_message(f"Exported {out_path.name}")
            return str(out_path)
        except Exception as exc:
            self.set_status_message(f"Export failed: {exc}")
            return ""

    def import_custom_theme(self, archive_path: str, *, trust_code: bool = False) -> bool:
        try:
            inst = self.theme_registry.import_theme(archive_path, trust_code=trust_code)
            self.bridge.configChanged.emit()
            self.set_status_message(f"Imported theme '{inst.manifest.name}'")
            return True
        except Exception as exc:
            self.set_status_message(f"Theme import failed: {exc}")
            return False

    def apply_layout_preset(self, preset_id: str) -> None:
        pid = str(preset_id or "dev").strip().lower()
        preset = LAYOUT_PRESETS.get(pid)
        if preset is None:
            return
        self.config["layout_preset"] = pid
        ai_enabled = is_ai_features_enabled(self.config)
        en = dict(self.config.get("enabled_widgets", {}))
        for wid, flag in preset["enabled"].items():
            en[wid] = bool(flag and ai_enabled) if wid == "07_ai_assistant" else bool(flag)
        self.config["enabled_widgets"] = en
        anc = dict(self.config.get("widget_anchors", {}))
        anc.update(preset["anchors"])
        self.config["widget_anchors"] = anc
        self.config["zone_groups"] = dict(preset.get("zone_groups", {}))
        self.config = validate_and_normalize_config(self.config)
        self.bridge.configChanged.emit()
        self.schedule_save(
            changed_sections=["enabled_widgets", "widget_anchors", "zone_groups"],
            message=f"Applied '{preset['name']}' layout",
            immediate=True,
        )

    def install_widget_package(self, archive_path: str) -> bool:
        try:
            pkg = self.package_manager.install_from_archive(archive_path)
            en = dict(self.config.get("enabled_widgets", {}))
            en[pkg.manifest.widget_id] = True
            self.config["enabled_widgets"] = en
            anc = dict(self.config.get("widget_anchors", {}))
            anc[pkg.manifest.widget_id] = pkg.manifest.default_anchor
            self.config["widget_anchors"] = anc
            self.config = validate_and_normalize_config(self.config)
            self.bridge.configChanged.emit()
            self.schedule_save(
                changed_sections=["enabled_widgets", "widget_anchors"],
                message=f"Installed widget '{pkg.manifest.name}' (restart to load)",
                immediate=True,
            )
            return True
        except Exception as exc:
            self.set_status_message(f"Widget install failed: {exc}")
            return False

    def uninstall_widget_package(self, package_id: str) -> bool:
        ok = self.package_manager.uninstall(package_id)
        self.bridge.configChanged.emit()
        self.set_status_message(
            f"Uninstalled package '{package_id}'" if ok else f"Package not found: {package_id}"
        )
        return ok

    # -- Tab 1/2: Widgets, Schedules & Spatial Rules -----------------------

    def get_available_screens(self) -> list[dict[str, Any]]:
        """Enumerate all connected monitors (main monitor uses key '', others use screen name)."""
        from PySide6.QtGui import QGuiApplication

        from core.ui.LayerShellWindow import resolve_target_screen

        preferred = str(self.config.get("appearance", {}).get("target_monitor", "") or "").strip()
        main_scr = resolve_target_screen(preferred or None)
        screens = list(QGuiApplication.screens() or [])
        out: list[dict[str, Any]] = []
        seen_names: set[str] = set()

        def _entry(scr: Any, is_main: bool, idx: int) -> dict[str, Any]:
            g = scr.geometry()
            name = str(scr.name() or f"Display-{idx + 1}")
            w, h = max(1, int(g.width())), max(1, int(g.height()))
            key = "" if is_main else name
            short_label = "Main" if is_main else name
            return {
                "key": key,
                "name": name,
                "short_label": short_label,
                "label": f"Main ({name} {w}x{h})" if is_main else f"{name} ({w}x{h})",
                "width": w,
                "height": h,
                "x": int(g.x()),
                "y": int(g.y()),
                "is_main": is_main,
            }

        if main_scr is not None:
            out.append(_entry(main_scr, True, 0))
            seen_names.add(str(main_scr.name() or ""))

        for idx, scr in enumerate(screens):
            name = str(scr.name() or f"Display-{idx + 1}")
            if name in seen_names:
                continue
            out.append(_entry(scr, len(out) == 0, idx))
            seen_names.add(name)

        if not out:
            out.append(
                {
                    "key": "",
                    "name": "Primary",
                    "short_label": "Main",
                    "label": "Main (2560x1440)",
                    "width": 2560,
                    "height": 1440,
                    "x": 0,
                    "y": 0,
                    "is_main": True,
                }
            )
        return out

    def get_widgets_list(self) -> list[dict[str, Any]]:
        enabled_map = self.config.get("enabled_widgets", {})
        schedules = self.config.get("schedules", {})
        anchors = self.config.get("widget_anchors", build_default_widget_anchors())
        screens_cfg = self.config.get("widget_screens", build_default_widget_screens())
        avail = self.get_available_screens()
        screen_labels = {str(s["key"]): str(s["short_label"]) for s in avail}
        out: list[dict[str, Any]] = []
        all_ids = dict.fromkeys(
            [*WIDGET_LABELS.keys(), *self.daemon.plugins.keys(), *enabled_map.keys(), *schedules.keys()]
        )
        for wid in all_ids:
            if wid == "09_settings_hub":
                continue
            plugin = self.daemon.plugins.get(wid)
            meta = WIDGET_METADATA.get(wid, {})
            rule = schedules.get(wid, {})
            default_anchor = (
                DEFAULT_WIDGET_ANCHORS.get(wid)
                or (str(plugin.anchor) if plugin is not None else "top_left")
            )
            anchor = str(anchors.get(wid, default_anchor))
            if anchor not in ANCHOR_ZONE_LABELS:
                anchor = default_anchor
            anchor_label = ANCHOR_ZONE_LABELS.get(anchor, "Top-Left")
            scr_key = str(screens_cfg.get(wid, "") or "")
            scr_label = screen_labels.get(scr_key, scr_key if scr_key else "Main")
            ext_meta = plugin.extra_meta if (plugin is not None and isinstance(plugin.extra_meta, dict)) else {}
            display_name = meta.get("name") or (plugin.display_name if plugin is not None else WIDGET_LABELS.get(wid, wid))
            desc = meta.get("description") or str(ext_meta.get("description") or "Modular desktop widget")
            icon_name = meta.get("icon") or str(ext_meta.get("icon_name") or "sparkle")
            out.append(
                {
                    "widget_id": wid,
                    "display_name": display_name,
                    "full_label": WIDGET_LABELS.get(wid, display_name),
                    "description": desc,
                    "anchor": anchor,
                    "anchor_label": anchor_label,
                    "screen": scr_key,
                    "screen_label": scr_label,
                    "spot_key": spot_key(scr_key, anchor),
                    "default_anchor": default_anchor,
                    "slot_label": anchor_label,
                    "icon": icon_name,
                    "widget_enabled": bool(enabled_map.get(wid, True)),
                    "ai_locked": (wid == "07_ai_assistant" and not is_ai_features_enabled(self.config)),
                    "schedule_enabled": bool(rule.get("enabled", False)),
                    "start": str(rule.get("start", "00:00")),
                    "end": str(rule.get("end", "23:59")),
                    "weekdays": list(rule.get("weekdays", [0, 1, 2, 3, 4, 5, 6])),
                }
            )
        return out

    def set_widget_anchor(
        self, widget_id: str, target_anchor: str, *, drop_mode: str = ""
    ) -> None:
        screens_cfg = self.config.get("widget_screens", build_default_widget_screens())
        cur_screen = str(screens_cfg.get(str(widget_id or "").strip(), "") or "")
        self.set_widget_placement(
            widget_id, target_anchor, target_screen=cur_screen, drop_mode=drop_mode
        )

    def set_widget_placement(
        self,
        widget_id: str,
        target_anchor: str,
        *,
        target_screen: str | None = None,
        drop_mode: str = "",
    ) -> None:
        wid = str(widget_id or "").strip()
        zone = str(target_anchor or "").strip().lower()
        if not wid or wid == "09_settings_hub" or zone not in ANCHOR_ZONE_ORDER:
            return
        anchors = dict(self.config.get("widget_anchors", build_default_widget_anchors()))
        screens_cfg = dict(self.config.get("widget_screens", build_default_widget_screens()))
        old_anchor = anchors.get(wid, DEFAULT_WIDGET_ANCHORS.get(wid, "top_left"))
        old_screen = str(screens_cfg.get(wid, "") or "")
        new_screen = old_screen if target_screen is None else str(target_screen or "").strip()
        if new_screen.lower() in ("primary", "main", "default"):
            new_screen = ""
        if old_anchor == zone and old_screen == new_screen:
            return

        mode = str(
            drop_mode or self.config.get("spatial_rules", {}).get("anchor_drop_mode", "stack")
        ).strip().lower()
        if mode == "swap":
            occupants = [
                other_id
                for other_id, other_zone in anchors.items()
                if other_id != wid
                and other_zone == zone
                and str(screens_cfg.get(other_id, "") or "") == new_screen
            ]
            for other_id in occupants:
                anchors[other_id] = old_anchor
                screens_cfg[other_id] = old_screen

        anchors[wid] = zone
        screens_cfg[wid] = new_screen
        self.config["widget_anchors"] = anchors
        self.config["widget_screens"] = screens_cfg

        # Keep top_left_default_slot synced with a widget currently anchored to main top_left
        enabled_map = self.config.get("enabled_widgets", {})
        tl_widgets = [
            k for k, v in anchors.items() if v == "top_left" and str(screens_cfg.get(k, "") or "") == ""
        ]
        cur_tl_default = self.config.get("spatial_rules", {}).get("top_left_default_slot")
        if tl_widgets and cur_tl_default not in tl_widgets:
            enabled_tl = [k for k in tl_widgets if bool(enabled_map.get(k, True))]
            self.config["spatial_rules"]["top_left_default_slot"] = (
                enabled_tl[0] if enabled_tl else tl_widgets[0]
            )

        self.config = validate_and_normalize_config(self.config)
        self.bridge.schedulesChanged.emit()
        meta = WIDGET_METADATA.get(wid, {})
        label = meta.get("name", WIDGET_LABELS.get(wid, wid))
        zone_label = ANCHOR_ZONE_LABELS.get(zone, zone)
        scr_suffix = f" ({new_screen})" if new_screen else ""
        action_verb = "Swapped" if mode == "swap" else "Moved"
        self.schedule_save(
            changed_sections=["widget_anchors", "widget_screens", "spatial_rules"],
            message=f"{action_verb} {label} to {zone_label}{scr_suffix}",
            immediate=True,
        )

    def set_zone_grouped(self, screen_key: str, zone_id: str, grouped: bool) -> None:
        zone = str(zone_id or "").strip().lower()
        if zone not in ANCHOR_ZONE_ORDER:
            return
        sk = str(screen_key or "").strip()
        if sk.lower() in ("primary", "main", "default"):
            sk = ""
        key = spot_key(sk, zone)
        groups = dict(self.config.get("zone_groups", build_default_zone_groups()))
        groups[key] = bool(grouped)
        self.config["zone_groups"] = groups
        self.config = validate_and_normalize_config(self.config)
        self.bridge.schedulesChanged.emit()
        zone_label = ANCHOR_ZONE_LABELS.get(zone, zone)
        scr_suffix = f" ({sk})" if sk else ""
        state_word = "Grouped" if grouped else "Ungrouped"
        self.schedule_save(
            changed_sections=["zone_groups"],
            message=f"{state_word} {zone_label}{scr_suffix}",
            immediate=True,
        )

    def reset_widget_anchors(self) -> None:
        self.config["widget_anchors"] = build_default_widget_anchors()
        self.config["widget_screens"] = build_default_widget_screens()
        self.config["zone_groups"] = build_default_zone_groups()
        self.config["spatial_rules"]["top_left_default_slot"] = DEFAULT_TOP_LEFT_SLOTS[0]
        self.config = validate_and_normalize_config(self.config)
        self.bridge.schedulesChanged.emit()
        self.schedule_save(
            changed_sections=["widget_anchors", "widget_screens", "zone_groups", "spatial_rules"],
            message="Widget layout reset to defaults",
            immediate=True,
        )

    def set_anchor_drop_mode(self, mode: str) -> None:
        norm = str(mode or "stack").strip().lower()
        if norm not in ("stack", "swap"):
            norm = "stack"
        self.update_spatial_rule("anchor_drop_mode", norm)

    def set_widget_enabled(self, widget_id: str, enabled: bool) -> None:
        wid = str(widget_id or "").strip()
        if not wid or wid == "09_settings_hub":
            return
        if wid == "07_ai_assistant" and bool(enabled) and not is_ai_features_enabled(self.config):
            self.bridge.schedulesChanged.emit()
            self.set_status_message(
                "Integrated AI features are disabled. Re-enable them in AI Companion settings."
            )
            return
        enabled_map = dict(self.config.get("enabled_widgets", {}))
        enabled_map[wid] = bool(enabled)
        self.config["enabled_widgets"] = enabled_map

        # If the currently selected Top-Left default widget was disabled, switch to an enabled one
        if not enabled and self.config.get("spatial_rules", {}).get("top_left_default_slot") == wid:
            for cand in DEFAULT_TOP_LEFT_SLOTS:
                if bool(enabled_map.get(cand, True)):
                    self.config["spatial_rules"]["top_left_default_slot"] = cand
                    break

        self.config = validate_and_normalize_config(self.config)
        disabled_tl = {
            s for s in DEFAULT_TOP_LEFT_SLOTS if not bool(self.config["enabled_widgets"].get(s, True))
        }
        if hasattr(self.daemon.slot_mutex, "set_disabled_slots"):
            self.daemon.slot_mutex.set_disabled_slots(disabled_tl)
        self.bridge.schedulesChanged.emit()
        meta = WIDGET_METADATA.get(wid, {})
        label = meta.get("name", WIDGET_LABELS.get(wid, wid))
        state_word = "enabled" if enabled else "disabled"
        self.schedule_save(
            changed_sections=["enabled_widgets", "spatial_rules"],
            message=f"{label} {state_word}",
        )

    def get_schedules_list(self) -> list[dict[str, Any]]:
        schedules = self.config.get("schedules", {})
        out: list[dict[str, Any]] = []
        for wid in dict.fromkeys([*WIDGET_LABELS.keys(), *schedules.keys()]):
            rule = schedules.get(wid, {})
            out.append(
                {
                    "widget_id": wid,
                    "display_name": WIDGET_LABELS.get(wid, wid),
                    "enabled": bool(rule.get("enabled", False)),
                    "start": str(rule.get("start", "00:00")),
                    "end": str(rule.get("end", "23:59")),
                    "weekdays": list(rule.get("weekdays", [0, 1, 2, 3, 4, 5, 6])),
                }
            )
        return out

    def update_schedule(
        self,
        widget_id: str,
        *,
        enabled: bool | None = None,
        start: str | None = None,
        end: str | None = None,
        weekdays: list[int] | None = None,
    ) -> None:
        schedules = dict(self.config.get("schedules", {}))
        entry = dict(
            schedules.get(
                widget_id,
                {"enabled": True, "start": "00:00", "end": "23:59", "weekdays": [0, 1, 2, 3, 4, 5, 6]},
            )
        )
        if enabled is not None:
            entry["enabled"] = bool(enabled)
        if start is not None:
            entry["start"] = start
        if end is not None:
            entry["end"] = end
        if weekdays is not None:
            entry["weekdays"] = weekdays
        schedules[widget_id] = entry
        self.config["schedules"] = schedules
        self.config = validate_and_normalize_config(self.config)
        self.daemon.scheduler.load_from_config(self.config["schedules"])
        self.bridge.schedulesChanged.emit()
        self.schedule_save(changed_sections=["schedules"], message="Schedule updated")

    def toggle_schedule_weekday(self, widget_id: str, weekday: int) -> None:
        if not (0 <= weekday <= 6):
            return
        schedules = self.config.get("schedules", {})
        entry = schedules.get(widget_id, {})
        days = list(entry.get("weekdays", [0, 1, 2, 3, 4, 5, 6]))
        if weekday in days and len(days) > 1:
            days.remove(weekday)
        elif weekday not in days:
            days.append(weekday)
            days.sort()
        self.update_schedule(widget_id, weekdays=days)

    def update_spatial_rule(self, key: str, value: Any) -> None:
        spatial = dict(self.config.get("spatial_rules", {}))
        if key not in spatial:
            return
        spatial[key] = value
        self.config["spatial_rules"] = spatial
        self.config = validate_and_normalize_config(self.config)
        self.bridge.schedulesChanged.emit()
        self.schedule_save(
            changed_sections=["spatial_rules"],
            message="Behavior updated",
        )

    # -- Tab 3: Global Keybinds --------------------------------------------

    def get_keybinds_list(self) -> list[dict[str, str]]:
        tokens = load_design_tokens()
        defaults = tokens.get("default_global_keybinds", {})
        kb_cfg = self.config.get("keybinds", {})
        out: list[dict[str, str]] = []
        for action_id in dict.fromkeys([*defaults.keys(), *kb_cfg.keys()]):
            registered = self.daemon.keybinds.shortcuts.get(action_id)
            friendly = (
                registered.friendly_name
                if registered is not None
                else action_id.replace("_", " ").title()
            )
            out.append(
                {
                    "action_id": action_id,
                    "friendly_name": friendly,
                    "key_sequence": str(kb_cfg.get(action_id, defaults.get(action_id, ""))),
                    "default_sequence": str(defaults.get(action_id, "")),
                }
            )
        return out

    def update_keybind(self, action_id: str, key_sequence: str) -> None:
        seq = key_sequence.strip()
        if not seq:
            return
        kb = dict(self.config.get("keybinds", {}))
        kb[action_id] = seq
        self.config["keybinds"] = kb
        self.config = validate_and_normalize_config(self.config)
        existing = self.daemon.keybinds.shortcuts.get(action_id)
        friendly = existing.friendly_name if existing else action_id.replace("_", " ").title()
        self.daemon.keybinds.register_shortcut(action_id, friendly, seq)
        self.bridge.keybindsChanged.emit()
        self.schedule_save(changed_sections=["keybinds"], message="Shortcut updated")

    def reset_keybinds_defaults(self) -> None:
        self.config["keybinds"] = build_default_config()["keybinds"]
        self.daemon.keybinds.load_defaults_from_tokens()
        self.bridge.keybindsChanged.emit()
        self.schedule_save(
            changed_sections=["keybinds"],
            message="Shortcuts reset to defaults",
            immediate=True,
        )

    # -- Tab 4: Accounts & Vault (STRICT VAULT-ONLY STORAGE) ---------------

    def get_account_status_list(self) -> list[dict[str, Any]]:
        return [dict(self.account_statuses[svc]) for svc in self.VAULT_SERVICES]

    async def save_config(
        self,
        new_config: dict[str, Any],
        *,
        reject_secrets: bool = False,
        changed_sections: list[str] | None = None,
        emit_signals: bool = True,
    ) -> dict[str, Any]:
        async with self._get_save_lock():
            saved = await self.store.save(
                new_config, reject_secrets=reject_secrets, changed_sections=changed_sections
            )
            self.config = saved
            self.bubble_preview = self._compute_bubble_preview()
            if emit_signals:
                self._emit_for_sections(changed_sections)
            return saved

    async def save_credentials(self, service: str, fields: dict[str, str]) -> list[str]:
        """Persist credentials strictly to ``daemon.secrets_vault`` (NEVER config.json)."""
        written: list[str] = []
        for key, raw_val in fields.items():
            val = str(raw_val).strip()
            if val:
                await self.daemon.secrets_vault.set_secret(service, key, val)
                written.append(key)
        await self.refresh_account_statuses()
        self.set_status_message(
            f"Saved {len(written)} secret(s) for '{service}' to SecretsVault"
            if written
            else f"No non-empty fields provided for '{service}'"
        )
        return written

    async def clear_credentials(self, service: str) -> None:
        meta = self.VAULT_SERVICES.get(service)
        keys = meta[1] if meta is not None else ()
        for key in keys:
            await self.daemon.secrets_vault.delete_secret(service, key)
        await self.refresh_account_statuses()
        self.set_status_message(f"Cleared '{service}' credentials from SecretsVault")

    async def test_vault_connection(self, service: str) -> bool:
        await self.refresh_account_statuses()
        status = self.account_statuses.get(service, {})
        ok = bool(status.get("configured", False))
        self.set_status_message(
            f"Vault check '{service}': CONFIGURED ({len(status.get('present_keys', []))} keys)"
            if ok
            else f"Vault check '{service}': NOT SET"
        )
        return ok

    async def refresh_account_statuses(self) -> dict[str, dict[str, Any]]:
        from widgets.w08_mailbox_notifications.google_oauth import read_google_session

        for svc, (label, keys, label_key) in self.VAULT_SERVICES.items():
            if svc == "google":
                gsess = await read_google_session(
                    self.daemon.secrets_vault, config=self.config
                )
                present = [k for k in keys if gsess.get(k)]
                configured = bool(gsess.get("access_token") or gsess.get("refresh_token"))
                label_val = gsess.get("email", "")
                self.account_statuses[svc] = {
                    "service": svc,
                    "label": label,
                    "short_label": self.VAULT_SHORT_LABELS.get(svc, label),
                    "configured": configured,
                    "status_pill": "Connected" if configured else "Browser Login",
                    "present_keys": present,
                    "label_value": label_val,
                }
                continue

            present = []
            label_val = ""
            for k in keys:
                val = await self.daemon.secrets_vault.get_secret(svc, k)
                if val:
                    present.append(k)
                    if label_key == k:
                        label_val = val
            configured = len(present) > 0
            self.account_statuses[svc] = {
                "service": svc,
                "label": label,
                "short_label": self.VAULT_SHORT_LABELS.get(svc, label),
                "configured": configured,
                "status_pill": "Connected" if configured else "Not Set",
                "present_keys": present,
                "label_value": label_val,
            }
        self.bridge.accountsChanged.emit()
        return dict(self.account_statuses)

    # -- Tab 5: AI Companion (07) ------------------------------------------

    _MODEL_FAMILY_PATHS: dict[str, tuple[str, str, str]] = {
        "qwen3.5": (
            "~/.local/share/smart-widgets/models/Qwen3.5-2B-Q4_K_M.gguf",
            "~/.local/share/smart-widgets/models/Qwen3.5-4B-Q4_K_M.gguf",
            "~/.local/share/smart-widgets/models/Qwen3.5-4B-Q4_K_M.gguf",
        ),
        "gemma4": (
            "~/.local/share/smart-widgets/models/gemma-4-E2B-it-Q4_K_M.gguf",
            "~/.local/share/smart-widgets/models/gemma-4-E4B-it-Q4_K_M.gguf",
            "~/.local/share/smart-widgets/models/gemma-4-12B-it-Q4_K_M.gguf",
        ),
        "gemma3": (
            "~/.local/share/smart-widgets/models/gemma-3-1b-it-Q4_K_M.gguf",
            "~/.local/share/smart-widgets/models/gemma-3-4b-it-Q4_K_M.gguf",
            "~/.local/share/smart-widgets/models/gemma-3-12b-it-Q4_K_M.gguf",
        ),
        "qwen2.5": (
            "~/.local/share/smart-widgets/models/Qwen2.5-1.5B-Instruct-Q4_K_M.gguf",
            "~/.local/share/smart-widgets/models/Qwen2.5-3B-Instruct-Q4_K_M.gguf",
            "~/.local/share/smart-widgets/models/Qwen2.5-14B-Instruct-Q4_K_M.gguf",
        ),
    }

    def set_ai_features_enabled(self, enabled: bool) -> None:
        target = bool(enabled)
        ai_cfg = dict(self.config.get("ai_companion", {}))
        ai_cfg["enabled"] = target
        if target and str(ai_cfg.get("ai_tier", "strong_hybrid")).strip().lower() == "none":
            ai_cfg["ai_tier"] = "light"
        en = dict(self.config.get("enabled_widgets", {}))
        en["07_ai_assistant"] = target
        self.config["ai_companion"] = ai_cfg
        self.config["enabled_widgets"] = en
        self.config = validate_and_normalize_config(self.config)
        self.diagnostics["ai_features_enabled"] = is_ai_features_enabled(self.config)
        self.bridge.aiConfigChanged.emit()
        self.bridge.schedulesChanged.emit()
        self.bridge.configChanged.emit()
        self.bridge.diagnosticsChanged.emit()
        self.schedule_save(
            changed_sections=["ai_companion", "enabled_widgets"],
            message=(
                "Integrated AI features enabled"
                if target
                else "Integrated AI features disabled (AI services stopped)"
            ),
            immediate=True,
        )

    def update_ai_param(self, key: str, value: Any) -> None:
        ai_cfg = dict(self.config.get("ai_companion", {}))
        if key not in ai_cfg:
            return
        ai_cfg[key] = value
        if key == "discord_virtual_mic" and not bool(value):
            ai_cfg["discord_vc_listen"] = False
        if key == "memory_brain_path":
            ai_cfg["obsidian_vault_path"] = value
        elif key == "obsidian_vault_path":
            ai_cfg["memory_brain_path"] = value
        self.config["ai_companion"] = ai_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bridge.aiConfigChanged.emit()
        self.schedule_save(changed_sections=["ai_companion"], message="AI settings updated")

    def set_ai_model_family(self, family: str) -> None:
        norm = family.strip().lower()
        if norm not in self._MODEL_FAMILY_PATHS:
            return
        m_small, m_med, m_dream = self._MODEL_FAMILY_PATHS[norm]
        ai_cfg = dict(self.config.get("ai_companion", {}))
        ai_cfg["model_family"] = norm
        ai_cfg["model_1_5b_path"] = m_small
        ai_cfg["model_3b_path"] = m_med
        ai_cfg["model_14b_path"] = m_dream
        self.config["ai_companion"] = ai_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bridge.aiConfigChanged.emit()
        self.schedule_save(
            changed_sections=["ai_companion"],
            message=f"Switched AI model preset to {norm.upper()}",
        )

    def get_memory_brain_stats_text(self) -> str:
        if not is_ai_features_enabled(self.config):
            return "Disabled (Zero Footprint)"
        ai_svc = self.daemon.services.get("07_ai_assistant")
        graph = getattr(ai_svc, "memory_graph", None) if ai_svc is not None else None
        if graph is not None and hasattr(graph, "brain_stats"):
            try:
                st = graph.brain_stats()
                return f"JSON Graph: {st.get('node_count', 0)} nodes, {st.get('edge_count', 0)} edges"
            except Exception:
                pass
        brain_dir = Path(self.bridge.memoryBrainPath).expanduser()
        nodes_dir = brain_dir / "nodes"
        count = len(list(nodes_dir.glob("*.json"))) if nodes_dir.is_dir() else 0
        return f"JSON Graph: {count} node(s)"

    def open_external_url(self, url: str) -> None:
        clean = (url or "").strip()
        if not clean.startswith(("https://", "http://")):
            return
        opener = shutil.which("xdg-open")
        if opener:
            try:
                subprocess.Popen(
                    [opener, clean],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return
            except Exception:
                pass
        import webbrowser

        webbrowser.open(clean, new=2)

    async def trigger_ai_test_voice(self) -> None:
        if not is_ai_features_enabled(self.config):
            self.set_status_message("Integrated AI features are disabled")
            return
        now = time.monotonic()
        if "test_voice" in self._inflight_actions or (now - self._action_cooldowns.get("test_voice", 0.0)) < 1.0:
            return
        self._inflight_actions.add("test_voice")
        self._action_cooldowns["test_voice"] = now
        try:
            ai_svc = self.daemon.services.get("07_ai_assistant")
            if ai_svc is not None and hasattr(ai_svc, "handle_action"):
                self.set_status_message("Testing AI voice...")
                await ai_svc.handle_action("test_voice", {})
                return
            await self.daemon.ipc_bus.publish(
                "action",
                {"widget_id": "07_ai_assistant", "action": "test_voice", "args": {}},
            )
            self.set_status_message("Testing AI voice...")
        finally:
            self._inflight_actions.discard("test_voice")

    async def launch_google_sign_in(
        self, client_id: str = "", client_secret: str = ""
    ) -> dict[str, Any]:
        """Store any optional Google Client ID/JSON locally and run browser OAuth."""
        if "google_sign_in" in self._inflight_actions:
            self.set_status_message("Google Sign-In already in progress...")
            return {"ok": False, "error": "already_in_progress"}
        self._inflight_actions.add("google_sign_in")
        try:
            from widgets.w08_mailbox_notifications.google_oauth import (
                parse_google_client_json_or_id,
                run_google_oauth_flow,
                save_google_credentials,
            )

            parsed_cid, parsed_sec = parse_google_client_json_or_id(client_id, client_secret)
            if parsed_cid or parsed_sec:
                await save_google_credentials(
                    self.daemon.secrets_vault,
                    client_id=parsed_cid,
                    client_secret=parsed_sec,
                )

            self.set_status_message("Opening Google Sign-In in your browser...")
            mailbox_svc = self.daemon.services.get("08_mailbox_notifications")
            if mailbox_svc is not None and hasattr(mailbox_svc, "sign_in_google"):
                result = await mailbox_svc.sign_in_google()
            else:
                result = await run_google_oauth_flow(
                    self.daemon.secrets_vault, config=self.daemon.config
                )

            await self.refresh_account_statuses()
            if isinstance(result, dict) and result.get("ok"):
                email = str(result.get("email") or "").strip()
                self.set_status_message(
                    f"Google connected ({email})" if email else "Google account connected"
                )
            else:
                err = (
                    str(result.get("error") or "Google Sign-In failed")
                    if isinstance(result, dict)
                    else "Google Sign-In failed"
                )
                self.set_status_message(err)
            return result if isinstance(result, dict) else {"ok": False}
        finally:
            self._inflight_actions.discard("google_sign_in")

    async def sign_out_google(self) -> None:
        from widgets.w08_mailbox_notifications.google_oauth import clear_google_session

        await clear_google_session(self.daemon.secrets_vault)
        await self.refresh_account_statuses()
        self.set_status_message("Signed out of Google browser session")

    def open_memory_brain_folder(self) -> None:
        brain_dir = Path(self.bridge.memoryBrainPath).expanduser()
        brain_dir.mkdir(parents=True, exist_ok=True)
        opener = shutil.which("xdg-open")
        if opener:
            try:
                subprocess.Popen(
                    [opener, str(brain_dir)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self.set_status_message(f"Opened AI's Memory Brain: {brain_dir}")
                return
            except Exception:
                pass
        self.set_status_message(f"AI's Memory Brain path: {brain_dir}")

    def list_avatar_packs(self) -> list[str]:
        packs: list[str] = []
        if AppPaths.AVATARS_DIR.exists():
            for child in sorted(AppPaths.AVATARS_DIR.iterdir()):
                if child.is_dir():
                    packs.append(child.name)
        if "starry_neko" not in packs:
            packs.insert(0, "starry_neko")
        return packs

    # -- Audio Input & Output Device Management ----------------------------

    def get_audio_outputs_list(self) -> list[dict[str, Any]]:
        preferred = str(self.config.get("audio", {}).get("output_device", "")).strip().lower()
        has_default = any(bool(d.get("is_default")) for d in self.audio_outputs)
        out: list[dict[str, Any]] = []
        for dev in self.audio_outputs:
            name = str(dev.get("name", ""))
            is_def = bool(dev.get("is_default", False))
            selected = is_def if has_default else (bool(preferred) and name.lower() == preferred)
            out.append(
                {
                    "id": int(dev.get("id", 0)),
                    "name": name,
                    "is_default": is_def,
                    "selected": selected,
                }
            )
        return out

    def get_audio_inputs_list(self) -> list[dict[str, Any]]:
        preferred = str(self.config.get("audio", {}).get("input_device", "")).strip().lower()
        has_default = any(bool(d.get("is_default")) for d in self.audio_inputs)
        out: list[dict[str, Any]] = []
        for dev in self.audio_inputs:
            name = str(dev.get("name", ""))
            is_def = bool(dev.get("is_default", False))
            selected = is_def if has_default else (bool(preferred) and name.lower() == preferred)
            out.append(
                {
                    "id": int(dev.get("id", 0)),
                    "name": name,
                    "is_default": is_def,
                    "selected": selected,
                }
            )
        return out

    def get_active_audio_output_name(self) -> str:
        for dev in self.audio_outputs:
            if dev.get("is_default"):
                return str(dev.get("name", ""))
        saved = str(self.config.get("audio", {}).get("output_device", "")).strip()
        if saved:
            return saved
        if self.audio_outputs:
            return str(self.audio_outputs[0].get("name", ""))
        return "System Default"

    def get_active_audio_input_name(self) -> str:
        for dev in self.audio_inputs:
            if dev.get("is_default"):
                return str(dev.get("name", ""))
        saved = str(self.config.get("audio", {}).get("input_device", "")).strip()
        if saved:
            return saved
        if self.audio_inputs:
            return str(self.audio_inputs[0].get("name", ""))
        return "System Default"

    @staticmethod
    def _probe_pipewire_devices_sync() -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]], str]:
        pipewire_bin = shutil.which("wpctl") or shutil.which("pw-cli")
        outputs: list[dict[str, Any]] = []
        inputs: list[dict[str, Any]] = []
        pw_summary = "Audio server unavailable"
        if pipewire_bin:
            pw_summary = "Ready"
            if shutil.which("wpctl"):
                try:
                    proc = subprocess.run(
                        ["wpctl", "status"],
                        capture_output=True,
                        text=True,
                        timeout=1.5,
                        check=False,
                    )
                    if proc.returncode == 0:
                        outputs, inputs = parse_wpctl_audio_devices(proc.stdout)
                        pw_summary = (
                            f"Active ({len(outputs)} out, {len(inputs)} in)"
                        )
                    else:
                        pw_summary = "Installed (no active session)"
                except Exception:
                    pw_summary = "Installed (session unavailable)"
        return (pipewire_bin is not None, outputs, inputs, pw_summary)

    @staticmethod
    def _probe_pipewire_sync() -> tuple[bool, list[str], str]:
        pw_avail, outputs, _inputs, pw_summary = SettingsHubService._probe_pipewire_devices_sync()
        sinks = [f"{d['id']}. {d['name']}" for d in outputs]
        return (pw_avail, sinks, pw_summary)

    async def refresh_audio_devices_async(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        pw_avail, outputs, inputs, pw_summary = await asyncio.to_thread(
            self._probe_pipewire_devices_sync
        )
        self.audio_outputs = outputs
        self.audio_inputs = inputs
        self.diagnostics = self._build_diagnostics_dict(
            pw_available=pw_avail,
            sinks=[f"{d['id']}. {d['name']}" for d in outputs],
            pw_summary=pw_summary,
        )
        self.bridge.audioChanged.emit()
        self.bridge.diagnosticsChanged.emit()
        return (self.get_audio_outputs_list(), self.get_audio_inputs_list())

    def schedule_refresh_audio_devices(self) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pw_avail, outputs, inputs, pw_summary = self._probe_pipewire_devices_sync()
            self.audio_outputs = outputs
            self.audio_inputs = inputs
            self.diagnostics = self._build_diagnostics_dict(
                pw_available=pw_avail,
                sinks=[f"{d['id']}. {d['name']}" for d in outputs],
                pw_summary=pw_summary,
            )
            self.bridge.audioChanged.emit()
            self.bridge.diagnosticsChanged.emit()
            self.set_status_message("Audio devices refreshed")
            return

        async def _run() -> None:
            await self.refresh_audio_devices_async()
            self.set_status_message("Audio devices refreshed")

        self.schedule_task(_run())

    async def _wpctl_set_default(self, node_id: int) -> bool:
        if node_id <= 0:
            return False
        wpctl = shutil.which("wpctl")
        if not wpctl:
            return False
        try:
            proc = await asyncio.create_subprocess_exec(
                wpctl,
                "set-default",
                str(int(node_id)),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            rc = await asyncio.wait_for(proc.wait(), timeout=2.0)
            return rc == 0
        except Exception:
            logger.debug("wpctl set-default %s failed", node_id, exc_info=True)
            return False

    async def select_audio_output(self, node_id: int, device_name: str = "") -> bool:
        """Switch PipeWire default output sink and persist preference across widgets."""
        resolved_name = device_name.strip()
        if not resolved_name:
            for dev in self.audio_outputs:
                if int(dev.get("id", 0)) == int(node_id):
                    resolved_name = str(dev.get("name", ""))
                    break

        applied = await self._wpctl_set_default(int(node_id))
        for dev in self.audio_outputs:
            dev["is_default"] = int(dev.get("id", 0)) == int(node_id)

        audio_cfg = dict(self.config.get("audio", {}))
        audio_cfg["output_device"] = resolved_name
        self.config["audio"] = audio_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bridge.audioChanged.emit()

        label = resolved_name or f"Output #{node_id}"
        self.schedule_save(
            changed_sections=["audio"],
            message=f"Audio output: {label}",
            immediate=True,
        )

        # Prompt Music Player widget to refresh its output sink list immediately
        music_svc = self.daemon.services.get("06_music_player")
        if music_svc is not None and hasattr(music_svc, "refresh_audio_sinks"):
            with contextlib.suppress(Exception):
                res = music_svc.refresh_audio_sinks()
                if asyncio.iscoroutine(res):
                    await res

        return applied or bool(resolved_name)

    async def select_audio_input(self, node_id: int, device_name: str = "") -> bool:
        """Switch PipeWire default microphone source and persist preference for AI STT."""
        resolved_name = device_name.strip()
        if not resolved_name:
            for dev in self.audio_inputs:
                if int(dev.get("id", 0)) == int(node_id):
                    resolved_name = str(dev.get("name", ""))
                    break

        applied = await self._wpctl_set_default(int(node_id))
        for dev in self.audio_inputs:
            dev["is_default"] = int(dev.get("id", 0)) == int(node_id)

        audio_cfg = dict(self.config.get("audio", {}))
        audio_cfg["input_device"] = resolved_name
        self.config["audio"] = audio_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bridge.audioChanged.emit()

        label = resolved_name or f"Input #{node_id}"
        self.schedule_save(
            changed_sections=["audio"],
            message=f"Microphone: {label}",
            immediate=True,
        )
        return applied or bool(resolved_name)

    # -- Tab 6: System Diagnostics -----------------------------------------

    def _build_diagnostics_dict(
        self,
        *,
        pw_available: bool,
        sinks: list[str],
        pw_summary: str,
    ) -> dict[str, Any]:
        kwin_main = AppPaths.KWIN_TRACKER_DIR / "main.js"
        kwin_meta = AppPaths.KWIN_TRACKER_DIR / "metadata.json"
        shader_qsb = AppPaths.SHADERS_DIR / "glass_mitosis.frag.qsb"
        shader_src = AppPaths.SHADERS_DIR / "glass_mitosis.frag"
        wallpaper_mode = bool(self.config.get("appearance", {}).get("wallpaper_mode", True))
        if self._kwin_glass_client is not None and hasattr(self._kwin_glass_client, "refresh_availability"):
            with contextlib.suppress(Exception):
                self._kwin_glass_client.refresh_availability(try_autoload=True)
        return {
            "kwin_script_installed": kwin_main.exists() and kwin_meta.exists(),
            "kwin_glass_active": bool(self.kwin_glass_active),
            "kwin_glass_version": str(self.kwin_glass_version),
            "kwin_window_count": len(getattr(self.daemon, "_window_rects", [])),
            "kwin_fullscreen_active": bool(getattr(self.daemon, "_fullscreen_active", False)),
            "kwin_active_app_class": str(getattr(self.daemon, "_active_app_class", "")),
            "shader_compiled_exists": shader_qsb.exists(),
            "shader_compiled_bytes": shader_qsb.stat().st_size if shader_qsb.exists() else 0,
            "shader_source_exists": shader_src.exists(),
            "shader_mode_label": (
                f"KWin Native Liquid Glass (v{self.kwin_glass_version or '1.0.0'})"
                if self.kwin_glass_active
                else ("Wallpaper Refraction Shader" if wallpaper_mode else "Live Window Blur")
            ),
            "pipewire_available": pw_available,
            "pipewire_sinks": sinks,
            "pipewire_summary": pw_summary,
            "ipc_bus_running": bool(self.daemon.ipc_bus.is_running),
            "ipc_socket_path": str(self.daemon.ipc_bus.socket_path),
            "loaded_plugin_count": len(self.daemon.plugins),
            "loaded_plugin_ids": sorted(self.daemon.plugins.keys()),
            "ai_features_enabled": is_ai_features_enabled(self.config),
        }

    def refresh_diagnostics(self, *, probe_pipewire: bool = True) -> dict[str, Any]:
        if probe_pipewire:
            pw_avail, sinks, pw_summary = self._probe_pipewire_sync()
        else:
            pw_avail = bool(
                self.diagnostics.get(
                    "pipewire_available",
                    (shutil.which("wpctl") or shutil.which("pw-cli")) is not None,
                )
            )
            sinks = list(self.diagnostics.get("pipewire_sinks", []))
            pw_summary = str(self.diagnostics.get("pipewire_summary", "Checking..."))
        self.diagnostics = self._build_diagnostics_dict(
            pw_available=pw_avail,
            sinks=sinks,
            pw_summary=pw_summary,
        )
        self.bridge.diagnosticsChanged.emit()
        return dict(self.diagnostics)

    async def refresh_diagnostics_async(self) -> dict[str, Any]:
        if "refresh_diagnostics" in self._inflight_actions:
            return dict(self.diagnostics)
        self._inflight_actions.add("refresh_diagnostics")
        try:
            pw_avail, outputs, inputs, pw_summary = await asyncio.to_thread(
                self._probe_pipewire_devices_sync
            )
            self.audio_outputs = outputs
            self.audio_inputs = inputs
            sinks = [f"{d['id']}. {d['name']}" for d in outputs]
            self.diagnostics = self._build_diagnostics_dict(
                pw_available=pw_avail,
                sinks=sinks,
                pw_summary=pw_summary,
            )
            self.bridge.audioChanged.emit()
            self.bridge.diagnosticsChanged.emit()
            return dict(self.diagnostics)
        finally:
            self._inflight_actions.discard("refresh_diagnostics")

    def schedule_refresh_diagnostics(self) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            self.refresh_diagnostics()
            self.set_status_message("Status refreshed")
            return

        async def _run() -> None:
            await self.refresh_diagnostics_async()
            self.set_status_message("Status refreshed")

        self.schedule_task(_run())

    async def reload_kwin_tracker(self) -> bool:
        """Sync & reload the KWin window tracker script via window_tracker + qdbus6."""
        if "reload_kwin" in self._inflight_actions:
            return False
        self._inflight_actions.add("reload_kwin")
        try:
            qdbus = shutil.which("qdbus6") or shutil.which("qdbus")
            if not qdbus:
                self.set_status_message("KWin reload unavailable")
                return False
            try:
                from core.daemon.window_tracker import _ensure_kwin_script_loaded

                await asyncio.to_thread(_ensure_kwin_script_loaded)
                self.set_status_message("Window tracker reloaded")
                return True
            except Exception:
                logger.debug("KWin tracker reload failed", exc_info=True)
                self.set_status_message("Window tracker reload skipped")
                return False
        finally:
            self._inflight_actions.discard("reload_kwin")

    def export_diagnostics_log(self, target_path: Path | None = None) -> Path:
        """Write a secret-free JSON diagnostics snapshot to disk."""
        self.refresh_diagnostics()
        if target_path is None:
            out_dir = AppPaths.user_data_dir()
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            target_path = out_dir / f"diagnostics_{stamp}.json"
        else:
            target_path = Path(target_path)
            target_path.parent.mkdir(parents=True, exist_ok=True)

        payload = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "diagnostics": self.diagnostics,
            "account_statuses": {
                svc: {
                    "configured": st["configured"],
                    "status_pill": st["status_pill"],
                    "key_count": len(st["present_keys"]),
                }
                for svc, st in self.account_statuses.items()
            },
            "config_sanitized": validate_and_normalize_config(self.config),
        }
        target_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        self.last_export_path = str(target_path)
        self.bridge.diagnosticsChanged.emit()
        return target_path
