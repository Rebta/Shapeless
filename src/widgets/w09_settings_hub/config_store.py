"""Atomic config persistence, secret-stripping validation, and optional KDE tray helper."""
from __future__ import annotations

import copy
import logging
import math
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.daemon.scheduler import DEFAULT_SCHEDULES
from core.daemon.slot_mutex import DEFAULT_TOP_LEFT_SLOTS, canonicalize_slot_id
from core.paths import AppPaths, load_design_tokens

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

# Keys that must NEVER be written to config.json (always routed to SecretsVault).
SECRET_KEY_EXACT: frozenset[str] = frozenset(
    {
        "password",
        "passwd",
        "token",
        "api_key",
        "apikey",
        "secret",
        "refresh_token",
        "access_token",
        "client_secret",
        "oauth_token",
        "oauth2_token",
        "private_key",
        "passphrase",
    }
)

SECRET_KEY_SUFFIXES: tuple[str, ...] = (
    "_password",
    "_passwd",
    "_token",
    "_api_key",
    "_apikey",
    "_secret",
    "_passphrase",
    "_private_key",
)

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

UI_STYLE_IDS: tuple[str, ...] = (
    "glassy",
    "matte_frost",
    "obsidian_flat",
    "tactile_soft",
)

UI_STYLE_MODE_MAP: dict[str, int] = {
    "glassy": 0,
    "matte_frost": 1,
    "obsidian_flat": 2,
    "tactile_soft": 3,
}

UI_STYLE_METADATA: tuple[dict[str, str], ...] = (
    {
        "id": "glassy",
        "name": "Glassy",
        "description": "Liquid refractive glass with optical blur, Snell edge bevel, and optional soft neumorphic edges",
    },
    {
        "id": "matte_frost",
        "name": "Matte Frost",
        "description": "Fluent / macOS acrylic frosted glass with diffused blur, zero distortion, and subtle frost micro-grain",
    },
    {
        "id": "obsidian_flat",
        "name": "Obsidian Flat",
        "description": "Linear / Raycast OLED minimal surface with deep charcoal fill, crisp hairline borders, and zero blur overhead",
    },
    {
        "id": "tactile_soft",
        "name": "Tactile Soft",
        "description": "True Soft UI neumorphism: matched muted ceramic surfaces, zero hard borders, and silky dual Gaussian shadows",
    },
)

STYLE_PRESET_KEYS: tuple[str, ...] = (
    "glass_render_mode",
    "media_tint_intensity",
    "glass_gain",
    "bg_blur",
    "edge_blur",
    "saturation",
    "contrast",
    "wallpaper_radius_px",
    "compact_radius_px",
    "inner_radius_scale",
    "neuro_edge_enabled",
    "neuro_edge_intensity",
    "neuro_panel_tone",
    "neuro_shadow_strength",
    "surface_color_hex",
    "surface_opacity",
    "grain_strength",
    "accent_override_hex",
)

ANCHOR_ZONE_ORDER: tuple[str, ...] = (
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

ANCHOR_ZONE_LABELS: dict[str, str] = {
    "top_left": "Top-Left",
    "top_center": "Top-Center",
    "top_right": "Top-Right",
    "left_center": "Left-Center",
    "center": "Center",
    "right_center": "Right-Center",
    "bottom_left": "Bottom-Left",
    "bottom_center": "Bottom-Center",
    "bottom_right": "Bottom-Right",
}

DEFAULT_WIDGET_ANCHORS: dict[str, str] = {
    "01_clock_pomodoro": "top_center",
    "02_anime_planning": "top_left",
    "03_osu_profile": "top_left",
    "04_steam_releases": "top_left",
    "05_market_portfolio": "top_right",
    "06_music_player": "bottom_left",
    "07_ai_assistant": "left_center",
    "08_mailbox_notifications": "top_left",
}

LAYOUT_PRESETS: dict[str, dict[str, Any]] = {
    "dev": {
        "name": "Dev (Intended Layout)",
        "description": "Author's signature layout: Clock top-center, grouped Top-Left stack, Market top-right, Music bottom-left, AI left-center.",
        "enabled": {
            "01_clock_pomodoro": True,
            "02_anime_planning": True,
            "03_osu_profile": True,
            "04_steam_releases": True,
            "05_market_portfolio": True,
            "06_music_player": True,
            "07_ai_assistant": True,
            "08_mailbox_notifications": True,
        },
        "anchors": dict(DEFAULT_WIDGET_ANCHORS),
        "zone_groups": {":top_left": True},
    },
    "minimal": {
        "name": "Minimal",
        "description": "Clean essentials only: Clock top-center, Music bottom-left, Mailbox & Alerts top-right.",
        "enabled": {
            "01_clock_pomodoro": True,
            "02_anime_planning": False,
            "03_osu_profile": False,
            "04_steam_releases": False,
            "05_market_portfolio": False,
            "06_music_player": True,
            "07_ai_assistant": False,
            "08_mailbox_notifications": True,
        },
        "anchors": {
            "01_clock_pomodoro": "top_center",
            "06_music_player": "bottom_left",
            "08_mailbox_notifications": "top_right",
        },
        "zone_groups": {},
    },
    "productivity": {
        "name": "Productivity",
        "description": "Focus-first workspace: Clock top-center, Mailbox top-left, Market top-right, AI left-center, Music bottom-left.",
        "enabled": {
            "01_clock_pomodoro": True,
            "02_anime_planning": False,
            "03_osu_profile": False,
            "04_steam_releases": False,
            "05_market_portfolio": True,
            "06_music_player": True,
            "07_ai_assistant": True,
            "08_mailbox_notifications": True,
        },
        "anchors": {
            "01_clock_pomodoro": "top_center",
            "05_market_portfolio": "top_right",
            "06_music_player": "bottom_left",
            "07_ai_assistant": "left_center",
            "08_mailbox_notifications": "top_left",
        },
        "zone_groups": {},
    },
}

WIDGET_LABELS: dict[str, str] = {
    "01_clock_pomodoro": "01 Clock + Pomodoro",
    "02_anime_planning": "02 Anime Planning",
    "03_osu_profile": "03 osu! Profile",
    "04_steam_releases": "04 Steam Library",
    "05_market_portfolio": "05 Market Portfolio",
    "06_music_player": "06 Music Player",
    "07_ai_assistant": "07 AI Companion",
    "08_mailbox_notifications": "08 Mailbox & Alerts",
}

WIDGET_METADATA: dict[str, dict[str, str]] = {
    "01_clock_pomodoro": {
        "name": "Clock & Pomodoro",
        "description": "Live clock, focus/break Pomodoro timer, and daily tasks drawer.",
        "slot": "Top-Center",
        "icon": "clock_schedule",
    },
    "02_anime_planning": {
        "name": "Anime Planning",
        "description": "Seasonal airing calendar, watchlist progress, and episode tracker.",
        "slot": "Top-Left",
        "icon": "star",
    },
    "03_osu_profile": {
        "name": "osu! Profile",
        "description": "Live rank, PP, top plays, recent scores, and beatmap audio preview.",
        "slot": "Top-Left",
        "icon": "sparkle",
    },
    "04_steam_releases": {
        "name": "Steam Library",
        "description": "Quick game launcher, playtime stats, and featured Steam releases.",
        "slot": "Top-Left",
        "icon": "shop_bag",
    },
    "05_market_portfolio": {
        "name": "Market Portfolio",
        "description": "Live TradingView quotes, confluence setup radar, charts, and paper trade journal.",
        "slot": "Top-Right",
        "icon": "chart_tv",
    },
    "06_music_player": {
        "name": "Music Player",
        "description": "MPRIS media controls, spectrum bars, synced lyrics, and fullscreen cinema.",
        "slot": "Bottom-Left",
        "icon": "headphones",
    },
    "07_ai_assistant": {
        "name": "AI Companion",
        "description": "Local bilingual voice & chat companion with animated avatar and artifact drawer.",
        "slot": "Left-Center",
        "icon": "cpu_telemetry",
    },
    "08_mailbox_notifications": {
        "name": "Mailbox & Alerts",
        "description": "Unified Gmail inbox preview and desktop notification center.",
        "slot": "Top-Left",
        "icon": "mail",
    },
}


def build_default_style_presets() -> dict[str, dict[str, Any]]:
    """Return clean per-style defaults so switching styles never overwrites user tuning."""
    tokens = load_design_tokens()
    optical = tokens.get("davinci_fusion_optical_pipeline", {})
    blur_nodes = optical.get("blur_nodes", {})
    color_corr = optical.get("color_correction", {})
    base_rect = optical.get("base_rectangle", {})
    return {
        "glassy": {
            "glass_render_mode": "dynamic",
            "media_tint_intensity": 0.42,
            "glass_gain": float(color_corr.get("gain", 0.65)),
            "bg_blur": float(blur_nodes.get("background_gaussian_blur", 0.120)),
            "edge_blur": float(blur_nodes.get("window_edge_gaussian_blur", 0.215)),
            "saturation": float(color_corr.get("saturation", 1.40)),
            "contrast": float(color_corr.get("contrast", 1.15)),
            "wallpaper_radius_px": int(base_rect.get("expanded_wallpaper_radius_px", 25)),
            "compact_radius_px": int(base_rect.get("compact_kde_window_radius_px", 15)),
            "inner_radius_scale": -1.0,
            "neuro_edge_enabled": False,
            "neuro_edge_intensity": 0.55,
            "neuro_panel_tone": 0.0,
            "neuro_shadow_strength": 1.0,
            "surface_color_hex": "#141c28",
            "surface_opacity": 0.22,
            "grain_strength": 0.0,
            "accent_override_hex": "",
        },
        "matte_frost": {
            "glass_render_mode": "dynamic",
            "media_tint_intensity": 0.30,
            "glass_gain": 0.72,
            "bg_blur": 0.36,
            "edge_blur": 0.0,
            "saturation": 1.08,
            "contrast": 1.04,
            "wallpaper_radius_px": 20,
            "compact_radius_px": 14,
            "inner_radius_scale": -1.0,
            "neuro_edge_enabled": False,
            "neuro_edge_intensity": 0.35,
            "neuro_panel_tone": 0.0,
            "neuro_shadow_strength": 1.0,
            "surface_color_hex": "#171e29",
            "surface_opacity": 0.46,
            "grain_strength": 0.035,
            "accent_override_hex": "",
        },
        "obsidian_flat": {
            "glass_render_mode": "dynamic",
            "media_tint_intensity": 0.28,
            "glass_gain": 1.0,
            "bg_blur": 0.0,
            "edge_blur": 0.0,
            "saturation": 1.0,
            "contrast": 1.0,
            "wallpaper_radius_px": 14,
            "compact_radius_px": 12,
            "inner_radius_scale": -1.0,
            "neuro_edge_enabled": False,
            "neuro_edge_intensity": 0.20,
            "neuro_panel_tone": 0.0,
            "neuro_shadow_strength": 1.0,
            "surface_color_hex": "#0d1017",
            "surface_opacity": 0.94,
            "grain_strength": 0.0,
            "accent_override_hex": "",
        },
        "tactile_soft": {
            "glass_render_mode": "dynamic",
            "media_tint_intensity": 0.34,
            "glass_gain": 0.95,
            "bg_blur": 0.0,
            "edge_blur": 0.0,
            "saturation": 1.0,
            "contrast": 1.0,
            "wallpaper_radius_px": 24,
            "compact_radius_px": 16,
            "inner_radius_scale": -1.0,
            "neuro_edge_enabled": True,
            "neuro_edge_intensity": 0.72,
            "neuro_panel_tone": 0.0,
            "neuro_shadow_strength": 1.0,
            "surface_color_hex": "#2b2e35",
            "surface_opacity": 1.0,
            "grain_strength": 0.008,
            "accent_override_hex": "",
        },
    }


def build_default_glass_mode_presets() -> dict[str, dict[str, Any]]:
    """Return separate default Dark Glass and Light Glass optical profiles."""
    base_glassy = build_default_style_presets()["glassy"]
    light_glassy = dict(base_glassy)
    light_glassy.update(
        {
            "glass_gain": 1.45,
            "bg_blur": 0.16,
            "edge_blur": 0.215,
            "saturation": 1.35,
            "contrast": 0.68,
            "surface_color_hex": "#eef2f8",
            "surface_opacity": 0.34,
        }
    )
    return {
        "dark": dict(base_glassy),
        "light": light_glassy,
    }


def compute_effective_inner_radius_scale(
    wallpaper_radius_px: float, inner_radius_scale: float
) -> float:
    """Resolve inner panel rounding factor (0.0..1.5); negative means Auto from outer radius."""
    try:
        raw = float(inner_radius_scale)
    except (TypeError, ValueError):
        raw = -1.0
    if math.isfinite(raw) and raw >= 0.0:
        return round(max(0.0, min(1.5, raw)), 3)
    try:
        outer = float(wallpaper_radius_px)
    except (TypeError, ValueError):
        outer = 25.0
    if not math.isfinite(outer):
        outer = 25.0
    return round(max(0.0, min(1.0, outer / 20.0)), 3)


def _normalize_single_style_preset(raw: Any, default_preset: dict[str, Any]) -> dict[str, Any]:
    src = raw if isinstance(raw, dict) else {}
    accent_hex = str(src.get("accent_override_hex", default_preset["accent_override_hex"])).strip()
    if accent_hex and not _HEX_COLOR_RE.match(accent_hex):
        accent_hex = ""
    surf_hex = str(src.get("surface_color_hex", default_preset["surface_color_hex"])).strip()
    if not _HEX_COLOR_RE.match(surf_hex):
        surf_hex = str(default_preset["surface_color_hex"])
    rm = str(src.get("glass_render_mode", default_preset["glass_render_mode"])).strip().lower()
    if rm not in ("dynamic", "prerendered"):
        rm = str(default_preset["glass_render_mode"])
    raw_inner_scale = src.get("inner_radius_scale", default_preset["inner_radius_scale"])
    try:
        inner_scale_val = float(raw_inner_scale)
    except (TypeError, ValueError):
        inner_scale_val = float(default_preset["inner_radius_scale"])
    if not math.isfinite(inner_scale_val) or inner_scale_val < 0.0:
        inner_scale_val = -1.0
    else:
        inner_scale_val = round(max(0.0, min(1.5, inner_scale_val)), 2)
    return {
        "glass_render_mode": rm,
        "media_tint_intensity": round(
            _clamp_float(src.get("media_tint_intensity"), default_preset["media_tint_intensity"], 0.0, 1.0),
            2,
        ),
        "glass_gain": round(_clamp_float(src.get("glass_gain"), default_preset["glass_gain"], 0.1, 2.0), 3),
        "bg_blur": round(_clamp_float(src.get("bg_blur"), default_preset["bg_blur"], 0.0, 1.0), 3),
        "edge_blur": round(_clamp_float(src.get("edge_blur"), default_preset["edge_blur"], 0.0, 1.0), 3),
        "saturation": round(_clamp_float(src.get("saturation"), default_preset["saturation"], 0.5, 2.5), 2),
        "contrast": round(_clamp_float(src.get("contrast"), default_preset["contrast"], 0.25, 2.0), 2),
        "wallpaper_radius_px": _clamp_int(
            src.get("wallpaper_radius_px"), default_preset["wallpaper_radius_px"], 0, 40
        ),
        "compact_radius_px": _clamp_int(
            src.get("compact_radius_px"), default_preset["compact_radius_px"], 0, 30
        ),
        "inner_radius_scale": inner_scale_val,
        "neuro_edge_enabled": bool(src.get("neuro_edge_enabled", default_preset["neuro_edge_enabled"])),
        "neuro_edge_intensity": round(
            _clamp_float(src.get("neuro_edge_intensity"), default_preset["neuro_edge_intensity"], 0.0, 1.0),
            2,
        ),
        "neuro_panel_tone": round(
            _clamp_float(src.get("neuro_panel_tone"), default_preset["neuro_panel_tone"], -0.50, 0.50),
            2,
        ),
        "neuro_shadow_strength": round(
            _clamp_float(src.get("neuro_shadow_strength"), default_preset["neuro_shadow_strength"], 0.20, 2.00),
            2,
        ),
        "surface_color_hex": surf_hex.lower(),
        "surface_opacity": round(
            _clamp_float(src.get("surface_opacity"), default_preset["surface_opacity"], 0.0, 1.0),
            2,
        ),
        "grain_strength": round(
            _clamp_float(src.get("grain_strength"), default_preset["grain_strength"], 0.0, 0.15),
            3,
        ),
        "accent_override_hex": accent_hex.lower() if accent_hex else "",
    }


def spot_key(screen_key: str, zone: str) -> str:
    """Canonical spot identifier combining monitor key ('' = Main) and anchor zone."""
    sk = str(screen_key or "").strip()
    z = str(zone or "top_left").strip().lower()
    return f"{sk}:{z}"


def build_default_widget_anchors() -> dict[str, str]:
    return dict(DEFAULT_WIDGET_ANCHORS)


def build_default_widget_screens() -> dict[str, str]:
    """Return default per-widget target screens ('' = primary/main monitor)."""
    return {wid: "" for wid in WIDGET_LABELS}


def build_default_zone_groups() -> dict[str, bool]:
    """Return default grouping flags per (screen:zone) spot."""
    return {spot_key("", "top_left"): True}


def build_default_enabled_widgets() -> dict[str, bool]:
    """Return default per-widget enabled flags (all user widgets enabled by default)."""
    return {wid: True for wid in WIDGET_LABELS}


class SecretInConfigError(ValueError):
    """Raised when strict secret validation detects credential keys in config payloads."""


def is_secret_key(key: str) -> bool:
    """Return True if ``key`` names a credential that belongs strictly in SecretsVault."""
    norm = str(key).strip().lower()
    if norm in SECRET_KEY_EXACT:
        return True
    return any(norm.endswith(sfx) for sfx in SECRET_KEY_SUFFIXES)


def find_secret_keys(obj: Any, prefix: str = "") -> list[str]:
    """Recursively collect dotted paths of any secret keys inside ``obj``."""
    found: list[str] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key_str = str(k)
            path = f"{prefix}.{key_str}" if prefix else key_str
            if is_secret_key(key_str):
                found.append(path)
            found.extend(find_secret_keys(v, path))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            found.extend(find_secret_keys(item, f"{prefix}[{idx}]"))
    return found


def strip_secrets(obj: Any) -> Any:
    """Return a deep copy of ``obj`` with all secret keys removed recursively."""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            if is_secret_key(str(k)):
                continue
            cleaned[str(k)] = strip_secrets(v)
        return cleaned
    if isinstance(obj, list):
        return [strip_secrets(item) for item in obj]
    return copy.deepcopy(obj)


def _clamp_float(val: Any, default: float, lo: float, hi: float) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if num != num:  # NaN guard
        return default
    return max(lo, min(hi, num))


def _clamp_int(val: Any, default: int, lo: int, hi: int) -> int:
    try:
        num = int(round(float(val)))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def _normalize_hhmm(val: Any, default: str) -> str:
    if isinstance(val, str):
        s = val.strip()
        if _HHMM_RE.match(s):
            return s
    return default


def _normalize_weekdays(val: Any, default: list[int]) -> list[int]:
    if not isinstance(val, (list, tuple)):
        return list(default)
    days: list[int] = []
    for item in val:
        try:
            d = int(item)
        except (TypeError, ValueError):
            continue
        if 0 <= d <= 6 and d not in days:
            days.append(d)
    days.sort()
    return days if days else list(default)


def build_default_schedules() -> dict[str, dict[str, Any]]:
    """Build default per-widget schedule rules aligned with ``core.daemon.scheduler``."""
    out: dict[str, dict[str, Any]] = {}
    for wid in WIDGET_LABELS:
        rule = DEFAULT_SCHEDULES.get(wid)
        if rule is not None:
            out[wid] = {
                "enabled": bool(rule.enabled),
                "start": rule.start.strftime("%H:%M"),
                "end": rule.end.strftime("%H:%M"),
                "weekdays": list(rule.weekdays),
            }
        else:
            out[wid] = {
                "enabled": False,
                "start": "00:00",
                "end": "23:59",
                "weekdays": [0, 1, 2, 3, 4, 5, 6],
            }
    return out


def is_ai_features_enabled(config: dict[str, Any] | None) -> bool:
    """Return True when integrated AI features are enabled in ``config``."""
    if not isinstance(config, dict):
        return True
    ai_cfg = config.get("ai_companion")
    if not isinstance(ai_cfg, dict):
        return True
    if "enabled" in ai_cfg and ai_cfg["enabled"] is not None:
        return bool(ai_cfg["enabled"])
    tier = str(ai_cfg.get("ai_tier", "strong_hybrid") or "strong_hybrid").strip().lower()
    return tier != "none"


def build_default_config() -> dict[str, Any]:
    """Return a fresh default configuration dictionary matching the V6 schema."""
    tokens = load_design_tokens()
    default_keybinds = dict(tokens.get("default_global_keybinds", {}))
    presets = build_default_style_presets()
    glass_modes = build_default_glass_mode_presets()
    default_style_def = presets["tactile_soft"]

    return {
        "setup_completed": False,
        "layout_preset": "dev",
        "appearance": {
            "ui_style": "tactile_soft",
            "glass_light_mode": False,
            "custom_theme_id": "",
            "glass_render_mode": default_style_def["glass_render_mode"],
            "media_tint_intensity": default_style_def["media_tint_intensity"],
            "wallpaper_mode": True,
            "glass_gain": default_style_def["glass_gain"],
            "bg_blur": default_style_def["bg_blur"],
            "edge_blur": default_style_def["edge_blur"],
            "saturation": default_style_def["saturation"],
            "contrast": default_style_def["contrast"],
            "wallpaper_radius_px": default_style_def["wallpaper_radius_px"],
            "compact_radius_px": default_style_def["compact_radius_px"],
            "inner_radius_scale": default_style_def["inner_radius_scale"],
            "neuro_edge_enabled": default_style_def["neuro_edge_enabled"],
            "neuro_edge_intensity": default_style_def["neuro_edge_intensity"],
            "neuro_panel_tone": default_style_def["neuro_panel_tone"],
            "neuro_shadow_strength": default_style_def["neuro_shadow_strength"],
            "surface_color_hex": default_style_def["surface_color_hex"],
            "surface_opacity": default_style_def["surface_opacity"],
            "grain_strength": default_style_def["grain_strength"],
            "scale_factor_override": 0.0,
            "accent_override_hex": default_style_def["accent_override_hex"],
            "style_presets": copy.deepcopy(presets),
            "glass_mode_presets": copy.deepcopy(glass_modes),
        },
        "enabled_widgets": build_default_enabled_widgets(),
        "widget_anchors": build_default_widget_anchors(),
        "widget_screens": build_default_widget_screens(),
        "zone_groups": build_default_zone_groups(),
        "schedules": build_default_schedules(),
        "spatial_rules": {
            "top_left_default_slot": "02_anime_planning",
            "anchor_drop_mode": "stack",
            "auto_tuck_enabled": True,
            "fullscreen_gaming_hide": True,
            "auto_mini_on_overlap": True,
            "hotspot_dwell_ms": 140,
            "hotspot_max_speed_px_s": 280,
            "hotspot_fade_out_delay_ms": 650,
            "disable_hotspots_in_fullscreen": True,
            "allow_widgets_over_fullscreen": True,
        },
        "keybinds": default_keybinds,
        "anime_site_base_url": "",
        "osu": {
            "preview_volume": 0.45,
        },
        "music": {
            "color_mode": "kde",
        },
        "audio": {
            "output_device": "",
            "input_device": "",
        },
        "market": {
            "data_source": "tradingview",
            "watchlist": [
                "XAUUSD",
                "EURUSD",
                "GBPUSD",
                "BTCUSD",
                "US100",
                "US500",
                "GER40",
            ],
        },
        "ai_companion": {
            "enabled": True,
            "ai_tier": "strong_hybrid",
            "cloud_offload_enabled": True,
            "hybrid_gpu_layers": 16,
            "hybrid_cpu_threads": 6,
            "memory_brain_path": "~/.local/share/smart-widgets/memory_brain",
            "obsidian_vault_path": "~/.local/share/smart-widgets/memory_brain",
            "model_family": "qwen3.5",
            "model_1_5b_path": "~/.local/share/smart-widgets/models/Qwen3.5-2B-Q4_K_M.gguf",
            "model_3b_path": "~/.local/share/smart-widgets/models/Qwen3.5-4B-Q4_K_M.gguf",
            "model_14b_path": "~/.local/share/smart-widgets/models/Qwen3.5-4B-Q4_K_M.gguf",
            "shm_hotswap_enabled": True,
            "agy_cli_template": "agy -p {prompt} --model gemini-4-hydrogen-low --output-format text",
            "voice_input_mode": "VAD",
            "tts_backend": "qwen3_tts",
            "voice_en": "af_heart",
            "voice_fr": "ff_siwis",
            "voice_speed": 1.0,
            "discord_virtual_mic": False,
            "discord_vc_listen": False,
            "avatar_pack": "starry_neko",
        },
    }


def validate_and_normalize_config(
    raw: dict[str, Any] | None, *, reject_secrets: bool = False
) -> dict[str, Any]:
    """Validate, clamp, default-fill, and strip all secrets from a config dict."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError("Configuration root must be a JSON object")

    if reject_secrets:
        detected = find_secret_keys(raw)
        if detected:
            raise SecretInConfigError(
                f"Credential keys are forbidden in config.json: {', '.join(detected)}"
            )

    clean_raw: dict[str, Any] = strip_secrets(raw)
    defaults = build_default_config()

    # Preserve non-secret unknown top-level widget sections (e.g. steam/osu/mailbox)
    result: dict[str, Any] = {}
    for k, v in clean_raw.items():
        if k not in defaults:
            result[k] = v

    result["setup_completed"] = bool(clean_raw.get("setup_completed", False))
    raw_lp = str(clean_raw.get("layout_preset", "dev") or "dev").strip().lower()
    result["layout_preset"] = raw_lp if raw_lp in ("dev", "minimal", "productivity", "custom") else "custom"

    # 1. appearance (with saved per-style presets)
    raw_app = clean_raw.get("appearance")
    app_in = raw_app if isinstance(raw_app, dict) else {}
    def_app = defaults["appearance"]
    def_presets = build_default_style_presets()

    scale_raw = app_in.get("scale_factor_override", def_app["scale_factor_override"])
    try:
        scale_val = float(scale_raw)
    except (TypeError, ValueError):
        scale_val = 0.0
    if scale_val <= 0.0:
        scale_val = 0.0
    else:
        scale_val = max(0.75, min(1.25, scale_val))

    ui_style_raw = str(app_in.get("ui_style", def_app["ui_style"])).strip().lower()
    ui_style = ui_style_raw if ui_style_raw in UI_STYLE_IDS else "tactile_soft"
    glass_light_mode = bool(app_in.get("glass_light_mode", False))

    raw_presets = app_in.get("style_presets")
    presets_in = raw_presets if isinstance(raw_presets, dict) else {}
    norm_presets: dict[str, dict[str, Any]] = {}
    for sid in UI_STYLE_IDS:
        norm_presets[sid] = _normalize_single_style_preset(presets_in.get(sid), def_presets[sid])

    def_glass_modes = build_default_glass_mode_presets()
    raw_glass_modes = app_in.get("glass_mode_presets")
    gm_in = raw_glass_modes if isinstance(raw_glass_modes, dict) else {}
    norm_glass_modes: dict[str, dict[str, Any]] = {
        "dark": _normalize_single_style_preset(gm_in.get("dark"), def_glass_modes["dark"]),
        "light": _normalize_single_style_preset(gm_in.get("light"), def_glass_modes["light"]),
    }

    # Active top-level keys take precedence and are mirrored into style_presets[ui_style]
    active_merged = dict(norm_presets[ui_style])
    for pk in STYLE_PRESET_KEYS:
        if pk in app_in:
            active_merged[pk] = app_in[pk]
    active_default = (
        def_glass_modes["light" if glass_light_mode else "dark"]
        if ui_style == "glassy"
        else def_presets[ui_style]
    )
    active_norm = _normalize_single_style_preset(active_merged, active_default)
    norm_presets[ui_style] = dict(active_norm)
    if ui_style == "glassy":
        norm_glass_modes["light" if glass_light_mode else "dark"] = dict(active_norm)

    result["appearance"] = {
        "ui_style": ui_style,
        "glass_light_mode": glass_light_mode,
        "custom_theme_id": str(app_in.get("custom_theme_id", "") or "").strip()[:64],
        "glass_render_mode": active_norm["glass_render_mode"],
        "media_tint_intensity": active_norm["media_tint_intensity"],
        "wallpaper_mode": bool(app_in.get("wallpaper_mode", def_app["wallpaper_mode"])),
        "glass_gain": active_norm["glass_gain"],
        "bg_blur": active_norm["bg_blur"],
        "edge_blur": active_norm["edge_blur"],
        "saturation": active_norm["saturation"],
        "contrast": active_norm["contrast"],
        "wallpaper_radius_px": active_norm["wallpaper_radius_px"],
        "compact_radius_px": active_norm["compact_radius_px"],
        "inner_radius_scale": active_norm["inner_radius_scale"],
        "neuro_edge_enabled": active_norm["neuro_edge_enabled"],
        "neuro_edge_intensity": active_norm["neuro_edge_intensity"],
        "neuro_panel_tone": active_norm["neuro_panel_tone"],
        "neuro_shadow_strength": active_norm["neuro_shadow_strength"],
        "surface_color_hex": active_norm["surface_color_hex"],
        "surface_opacity": active_norm["surface_opacity"],
        "grain_strength": active_norm["grain_strength"],
        "scale_factor_override": round(scale_val, 2),
        "accent_override_hex": active_norm["accent_override_hex"],
        "style_presets": norm_presets,
        "glass_mode_presets": norm_glass_modes,
    }

    # 1b. enabled_widgets (modular enable/disable per widget; preserves future widget IDs)
    raw_enabled = clean_raw.get("enabled_widgets")
    enabled_in = raw_enabled if isinstance(raw_enabled, dict) else {}
    def_enabled = defaults["enabled_widgets"]
    norm_enabled: dict[str, bool] = {}
    all_en_keys = list(dict.fromkeys([*def_enabled.keys(), *enabled_in.keys()]))
    for wid in all_en_keys:
        if wid == "09_settings_hub":
            continue
        norm_enabled[str(wid)] = bool(enabled_in.get(wid, def_enabled.get(wid, True)))
    result["enabled_widgets"] = norm_enabled

    # 1c. widget_anchors (modular per-widget screen anchor map across all 9 zones)
    raw_anchors = clean_raw.get("widget_anchors")
    anchors_in = raw_anchors if isinstance(raw_anchors, dict) else {}
    def_anchors = defaults["widget_anchors"]
    norm_anchors: dict[str, str] = {}
    all_anchor_keys = list(dict.fromkeys([*def_anchors.keys(), *anchors_in.keys()]))
    for wid in all_anchor_keys:
        if wid == "09_settings_hub":
            continue
        raw_z = str(anchors_in.get(wid, def_anchors.get(wid, "top_left"))).strip().lower()
        norm_anchors[str(wid)] = raw_z if raw_z in ANCHOR_ZONE_ORDER else def_anchors.get(wid, "top_left")
    result["widget_anchors"] = norm_anchors

    # 1d. widget_screens (multi-monitor assignment per widget; '' = main/primary monitor)
    raw_screens = clean_raw.get("widget_screens")
    screens_in = raw_screens if isinstance(raw_screens, dict) else {}
    def_screens = defaults["widget_screens"]
    norm_screens: dict[str, str] = {}
    all_screen_keys = list(dict.fromkeys([*def_screens.keys(), *screens_in.keys()]))
    for wid in all_screen_keys:
        if wid == "09_settings_hub":
            continue
        raw_s = str(screens_in.get(wid, def_screens.get(wid, "")) or "").strip()
        if raw_s.lower() in ("primary", "main", "default"):
            raw_s = ""
        norm_screens[str(wid)] = raw_s
    result["widget_screens"] = norm_screens

    # 1e. zone_groups (per-spot 'screen:zone' -> bool grouped cluster vs ungrouped simultaneous)
    raw_groups = clean_raw.get("zone_groups")
    groups_in = raw_groups if isinstance(raw_groups, dict) else {}
    norm_groups: dict[str, bool] = {}
    for k, v in groups_in.items():
        ks = str(k or "").strip()
        if ":" in ks:
            sk_part, z_part = ks.rsplit(":", 1)
            z_norm = z_part.strip().lower()
            sk_norm = "" if sk_part.strip().lower() in ("primary", "main", "default") else sk_part.strip()
            if z_norm in ANCHOR_ZONE_ORDER:
                norm_groups[spot_key(sk_norm, z_norm)] = bool(v)
        elif ks.lower() in ANCHOR_ZONE_ORDER:
            norm_groups[spot_key("", ks.lower())] = bool(v)
    if spot_key("", "top_left") not in norm_groups:
        norm_groups[spot_key("", "top_left")] = True
    result["zone_groups"] = norm_groups

    # 2. schedules
    raw_sched = clean_raw.get("schedules")
    sched_in = raw_sched if isinstance(raw_sched, dict) else {}
    def_sched = defaults["schedules"]
    norm_sched: dict[str, dict[str, Any]] = {}
    all_sched_keys = list(dict.fromkeys([*def_sched.keys(), *sched_in.keys()]))
    for wid in all_sched_keys:
        base_rule = def_sched.get(
            wid, {"enabled": True, "start": "00:00", "end": "23:59", "weekdays": [0, 1, 2, 3, 4, 5, 6]}
        )
        entry = sched_in.get(wid)
        if not isinstance(entry, dict):
            norm_sched[wid] = copy.deepcopy(base_rule)
            continue
        norm_sched[wid] = {
            "enabled": bool(entry.get("enabled", base_rule["enabled"])),
            "start": _normalize_hhmm(entry.get("start"), base_rule["start"]),
            "end": _normalize_hhmm(entry.get("end"), base_rule["end"]),
            "weekdays": _normalize_weekdays(entry.get("weekdays"), base_rule["weekdays"]),
        }
    result["schedules"] = norm_sched

    # 3. spatial_rules
    raw_spatial = clean_raw.get("spatial_rules")
    spatial_in = raw_spatial if isinstance(raw_spatial, dict) else {}
    def_spatial = defaults["spatial_rules"]
    slot_choice = canonicalize_slot_id(
        str(spatial_in.get("top_left_default_slot", def_spatial["top_left_default_slot"]))
    )
    if slot_choice not in DEFAULT_TOP_LEFT_SLOTS:
        slot_choice = def_spatial["top_left_default_slot"]
    drop_mode_raw = str(spatial_in.get("anchor_drop_mode", def_spatial["anchor_drop_mode"])).strip().lower()
    anchor_drop_mode = drop_mode_raw if drop_mode_raw in ("stack", "swap") else "stack"
    result["spatial_rules"] = {
        "top_left_default_slot": slot_choice,
        "anchor_drop_mode": anchor_drop_mode,
        "auto_tuck_enabled": bool(spatial_in.get("auto_tuck_enabled", def_spatial["auto_tuck_enabled"])),
        "fullscreen_gaming_hide": bool(
            spatial_in.get("fullscreen_gaming_hide", def_spatial["fullscreen_gaming_hide"])
        ),
        "auto_mini_on_overlap": bool(
            spatial_in.get("auto_mini_on_overlap", def_spatial["auto_mini_on_overlap"])
        ),
        "hotspot_dwell_ms": _clamp_int(
            spatial_in.get("hotspot_dwell_ms"), def_spatial["hotspot_dwell_ms"], 20, 1000
        ),
        "hotspot_max_speed_px_s": _clamp_int(
            spatial_in.get("hotspot_max_speed_px_s"), def_spatial["hotspot_max_speed_px_s"], 50, 1500
        ),
        "hotspot_fade_out_delay_ms": _clamp_int(
            spatial_in.get("hotspot_fade_out_delay_ms"),
            def_spatial["hotspot_fade_out_delay_ms"],
            100,
            5000,
        ),
        "disable_hotspots_in_fullscreen": bool(
            spatial_in.get(
                "disable_hotspots_in_fullscreen", def_spatial["disable_hotspots_in_fullscreen"]
            )
        ),
        "allow_widgets_over_fullscreen": bool(
            spatial_in.get(
                "allow_widgets_over_fullscreen", def_spatial["allow_widgets_over_fullscreen"]
            )
        ),
    }

    # 4. keybinds
    raw_kb = clean_raw.get("keybinds")
    kb_in = raw_kb if isinstance(raw_kb, dict) else {}
    norm_kb = dict(defaults["keybinds"])
    for action_id, seq in kb_in.items():
        if isinstance(action_id, str) and isinstance(seq, str) and seq.strip():
            norm_kb[action_id] = seq.strip()
    result["keybinds"] = norm_kb

    # 5. anime_site_base_url (optional user-configured streaming site URL or template)
    url_raw = str(clean_raw.get("anime_site_base_url", defaults["anime_site_base_url"]) or "").strip()
    if url_raw and not url_raw.startswith(("https://", "http://")):
        url_raw = f"https://{url_raw.lstrip('/')}"
    result["anime_site_base_url"] = url_raw.rstrip("/") if url_raw else ""

    # 6. osu
    raw_osu = clean_raw.get("osu")
    osu_in = raw_osu if isinstance(raw_osu, dict) else {}
    def_osu = defaults["osu"]
    result["osu"] = {
        "preview_volume": round(
            _clamp_float(osu_in.get("preview_volume"), def_osu["preview_volume"], 0.0, 1.0), 2
        ),
    }

    # 6b. music
    raw_music = clean_raw.get("music")
    music_in = raw_music if isinstance(raw_music, dict) else {}
    def_music = defaults["music"]
    color_mode = str(music_in.get("color_mode", def_music["color_mode"])).strip().lower()
    if color_mode not in ("kde", "album"):
        color_mode = def_music["color_mode"]
    result["music"] = {
        "color_mode": color_mode,
    }

    # 6c. audio (PipeWire output sink & input microphone preferences)
    raw_audio = clean_raw.get("audio")
    audio_in = raw_audio if isinstance(raw_audio, dict) else {}
    def_audio = defaults["audio"]
    result["audio"] = {
        "output_device": str(audio_in.get("output_device", def_audio["output_device"])).strip()[:160],
        "input_device": str(audio_in.get("input_device", def_audio["input_device"])).strip()[:160],
    }

    # 7. market
    raw_mkt = clean_raw.get("market")
    mkt_in = raw_mkt if isinstance(raw_mkt, dict) else {}
    def_mkt = defaults["market"]
    data_source = str(mkt_in.get("data_source", def_mkt["data_source"])).strip().lower()
    if data_source not in ("tradingview", "ctrader"):
        data_source = def_mkt["data_source"]
    raw_wl = mkt_in.get("watchlist", def_mkt["watchlist"])
    wl_norm: list[str] = []
    if isinstance(raw_wl, str):
        raw_wl = [s.strip() for s in raw_wl.split(",") if s.strip()]
    if isinstance(raw_wl, (list, tuple)):
        for sym in raw_wl:
            s = str(sym).strip().upper()
            if s and s not in wl_norm:
                wl_norm.append(s)
    if not wl_norm:
        wl_norm = list(def_mkt["watchlist"])
    result["market"] = {
        "data_source": data_source,
        "watchlist": wl_norm[:20],
    }

    # 8. ai_companion
    raw_ai = clean_raw.get("ai_companion")
    ai_in = raw_ai if isinstance(raw_ai, dict) else {}
    def_ai = defaults["ai_companion"]
    voice_mode = str(ai_in.get("voice_input_mode", def_ai["voice_input_mode"])).strip().upper()
    if voice_mode not in ("VAD", "PTT"):
        voice_mode = def_ai["voice_input_mode"]
    avatar_pack = str(ai_in.get("avatar_pack", def_ai["avatar_pack"])).strip() or def_ai["avatar_pack"]
    model_family = str(ai_in.get("model_family", def_ai["model_family"])).strip().lower()
    if model_family not in ("qwen3.5", "gemma4", "gemma3", "qwen2.5"):
        model_family = def_ai["model_family"]
    brain_path = (
        str(
            ai_in.get("memory_brain_path")
            or ai_in.get("obsidian_vault_path")
            or def_ai["memory_brain_path"]
        ).strip()
        or def_ai["memory_brain_path"]
    )
    voice_en = str(ai_in.get("voice_en", def_ai["voice_en"])).strip() or def_ai["voice_en"]
    voice_fr = str(ai_in.get("voice_fr", def_ai["voice_fr"])).strip() or def_ai["voice_fr"]
    voice_speed = round(_clamp_float(ai_in.get("voice_speed"), def_ai["voice_speed"], 0.75, 1.35), 2)
    tts_backend = str(ai_in.get("tts_backend", def_ai["tts_backend"])).strip().lower()
    if tts_backend not in ("qwen3_tts", "kokoro"):
        tts_backend = def_ai["tts_backend"]

    ai_tier_raw = str(ai_in.get("ai_tier", def_ai["ai_tier"]) or def_ai["ai_tier"]).strip().lower()
    ai_tier = ai_tier_raw if ai_tier_raw in ("none", "light", "medium_gpu", "strong_hybrid") else def_ai["ai_tier"]
    if "enabled" in ai_in and ai_in["enabled"] is not None:
        ai_enabled = bool(ai_in["enabled"])
    else:
        ai_enabled = ai_tier != "none"
    if ai_enabled and ai_tier == "none":
        ai_tier = "light"
    result["ai_companion"] = {
        "enabled": ai_enabled,
        "ai_tier": ai_tier,
        "cloud_offload_enabled": bool(ai_in.get("cloud_offload_enabled", def_ai["cloud_offload_enabled"])),
        "hybrid_gpu_layers": _clamp_int(ai_in.get("hybrid_gpu_layers"), def_ai["hybrid_gpu_layers"], 0, 99),
        "hybrid_cpu_threads": _clamp_int(ai_in.get("hybrid_cpu_threads"), def_ai["hybrid_cpu_threads"], 0, 32),
        "memory_brain_path": brain_path,
        "obsidian_vault_path": brain_path,
        "model_family": model_family,
        "model_1_5b_path": str(ai_in.get("model_1_5b_path", def_ai["model_1_5b_path"])).strip()
        or def_ai["model_1_5b_path"],
        "model_3b_path": str(ai_in.get("model_3b_path", def_ai["model_3b_path"])).strip()
        or def_ai["model_3b_path"],
        "model_14b_path": str(ai_in.get("model_14b_path", def_ai["model_14b_path"])).strip()
        or def_ai["model_14b_path"],
        "shm_hotswap_enabled": bool(ai_in.get("shm_hotswap_enabled", def_ai["shm_hotswap_enabled"])),
        "agy_cli_template": str(ai_in.get("agy_cli_template", def_ai["agy_cli_template"])).strip()
        or def_ai["agy_cli_template"],
        "voice_input_mode": voice_mode,
        "tts_backend": tts_backend,
        "voice_en": voice_en,
        "voice_fr": voice_fr,
        "voice_speed": voice_speed,
        "discord_virtual_mic": bool(ai_in.get("discord_virtual_mic", def_ai["discord_virtual_mic"])),
        "discord_vc_listen": (
            bool(ai_in.get("discord_vc_listen", def_ai["discord_vc_listen"]))
            if bool(ai_in.get("discord_virtual_mic", def_ai["discord_virtual_mic"]))
            else False
        ),
        "avatar_pack": avatar_pack,
    }

    if not ai_enabled:
        result["enabled_widgets"]["07_ai_assistant"] = False

    return result


class ConfigStore:
    """Atomic JSON configuration store for ``~/.config/smart-widgets/config.json``."""

    def __init__(
        self,
        daemon: "CoreDaemon | None" = None,
        config_path: Path | None = None,
    ) -> None:
        self.daemon = daemon
        if config_path is not None:
            self.config_path = Path(config_path)
        elif daemon is not None:
            self.config_path = Path(daemon.config_path)
        else:
            self.config_path = AppPaths.user_config_file()

    def load(self) -> dict[str, Any]:
        """Load and validate config.json (falls back to defaults if missing or invalid)."""
        import json

        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                return validate_and_normalize_config(raw, reject_secrets=False)
            except Exception:
                logger.warning("Failed reading %s; falling back to defaults", self.config_path)
        return build_default_config()

    def save_sync(
        self,
        config: dict[str, Any],
        *,
        reject_secrets: bool = False,
    ) -> dict[str, Any]:
        """Validate, strip secrets, and atomically replace ``config.json``."""
        import json

        normalized = validate_and_normalize_config(config, reject_secrets=reject_secrets)
        payload_text = json.dumps(normalized, indent=2, sort_keys=False) + "\n"

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.config_path.with_name(f"{self.config_path.name}.tmp")
        try:
            with tmp_path.open("w", encoding="utf-8") as fh:
                fh.write(payload_text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.config_path)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

        self._apply_to_daemon(normalized)
        return normalized

    async def save(
        self,
        config: dict[str, Any],
        *,
        reject_secrets: bool = False,
        changed_sections: list[str] | None = None,
    ) -> dict[str, Any]:
        """Atomically save config and broadcast ``config_updated`` on ``daemon.ipc_bus``."""
        saved = self.save_sync(config, reject_secrets=reject_secrets)
        if self.daemon is not None:
            await self.daemon.ipc_bus.publish(
                "config_updated",
                {
                    "source": "09_settings_hub",
                    "config": saved,
                    "changed_sections": list(changed_sections or []),
                },
            )
        return saved

    def _apply_to_daemon(self, normalized: dict[str, Any]) -> None:
        if self.daemon is None:
            return
        self.daemon.config = normalized
        schedules = normalized.get("schedules")
        if isinstance(schedules, dict):
            self.daemon.scheduler.load_from_config(schedules)
        keybinds = normalized.get("keybinds")
        if isinstance(keybinds, dict):
            for action_id, seq in keybinds.items():
                existing = self.daemon.keybinds.shortcuts.get(action_id)
                friendly = (
                    existing.friendly_name
                    if existing is not None
                    else action_id.replace("_", " ").title()
                )
                self.daemon.keybinds.register_shortcut(action_id, friendly, seq)


class TrayMenuController:
    """Native KDE Plasma 6 system tray icon & context menu (graceful no-op when headless).

    Includes:
    - KRunner-aligned shortcuts: Open Settings Hub, Restart Smart Widgets, Stop Smart Widgets
    - Hover submenu ("Display Widget") with a quick toggle/display action per widget
    - Toggle All Widgets & Reload KWin Tracker actions
    - Late-bound callback dispatch so shell hooks attached after setup() always fire cleanly
    """

    def __init__(
        self,
        *,
        on_open_settings: Callable[[], Any] | None = None,
        on_toggle_all: Callable[[], Any] | None = None,
        on_toggle_widget: Callable[[str], Any] | None = None,
        on_reload_kwin: Callable[[], Any] | None = None,
        on_restart: Callable[[], Any] | None = None,
        on_quit: Callable[[], Any] | None = None,
        get_widget_states: Callable[[], dict[str, dict[str, bool]]] | None = None,
        get_all_visible: Callable[[], bool] | None = None,
    ) -> None:
        self._on_open_settings = on_open_settings
        self._on_toggle_all = on_toggle_all
        self._on_toggle_widget = on_toggle_widget
        self._on_reload_kwin = on_reload_kwin
        self._on_restart = on_restart
        self._on_quit = on_quit
        self._get_widget_states = get_widget_states
        self._get_all_visible = get_all_visible
        self._tray: Any = None
        self._menu: Any = None
        self._widgets_submenu: Any = None
        self._actions: list[Any] = []
        self._widget_actions: dict[str, Any] = {}
        self._toggle_all_action: Any = None

    @property
    def is_active(self) -> bool:
        return self._tray is not None

    def set_callbacks(
        self,
        *,
        on_open_settings: Callable[[], Any] | None = None,
        on_toggle_all: Callable[[], Any] | None = None,
        on_toggle_widget: Callable[[str], Any] | None = None,
        on_reload_kwin: Callable[[], Any] | None = None,
        on_restart: Callable[[], Any] | None = None,
        on_quit: Callable[[], Any] | None = None,
        get_widget_states: Callable[[], dict[str, dict[str, bool]]] | None = None,
        get_all_visible: Callable[[], bool] | None = None,
    ) -> None:
        """Update callbacks safely even after setup() has already built the QMenu."""
        if on_open_settings is not None:
            self._on_open_settings = on_open_settings
        if on_toggle_all is not None:
            self._on_toggle_all = on_toggle_all
        if on_toggle_widget is not None:
            self._on_toggle_widget = on_toggle_widget
        if on_reload_kwin is not None:
            self._on_reload_kwin = on_reload_kwin
        if on_restart is not None:
            self._on_restart = on_restart
        if on_quit is not None:
            self._on_quit = on_quit
        if get_widget_states is not None:
            self._get_widget_states = get_widget_states
        if get_all_visible is not None:
            self._get_all_visible = get_all_visible
        self.refresh_widgets()

    @staticmethod
    def _load_icon(icon_name: str) -> Any:
        from PySide6.QtGui import QIcon

        path = AppPaths.ICONS_DIR / f"{icon_name}.svg"
        return QIcon(str(path)) if path.is_file() else QIcon()

    def _invoke(self, attr_name: str) -> None:
        cb = getattr(self, attr_name, None)
        if callable(cb):
            try:
                cb()
            except Exception:
                logger.exception("Tray action '%s' failed", attr_name)

    def _invoke_toggle_widget(self, widget_id: str) -> None:
        cb = self._on_toggle_widget
        if callable(cb):
            try:
                cb(widget_id)
            except Exception:
                logger.exception("Tray widget toggle failed for '%s'", widget_id)

    def refresh_widgets(self) -> None:
        """Sync hover-submenu checkmarks, enabled states, and Toggle All checked state."""
        states: dict[str, dict[str, bool]] = {}
        if callable(self._get_widget_states):
            try:
                raw = self._get_widget_states()
                if isinstance(raw, dict):
                    states = raw
            except Exception:
                logger.debug("Tray get_widget_states failed", exc_info=True)

        if self._widgets_submenu is not None:
            try:
                from PySide6.QtGui import QAction

                for wid in states:
                    if wid in self._widget_actions or wid == "09_settings_hub":
                        continue
                    meta = WIDGET_METADATA.get(wid, {})
                    name = str(meta.get("name") or WIDGET_LABELS.get(wid, wid.replace("ext_", "").replace("_", " ").title()))
                    icon_name = str(meta.get("icon", "image" if "storyboard" in wid else "sparkle"))
                    w_act = QAction(self._load_icon(icon_name), name, self._widgets_submenu)
                    w_act.setCheckable(True)
                    w_act.triggered.connect(
                        lambda _checked=False, target_wid=wid: self._invoke_toggle_widget(target_wid)
                    )
                    self._widgets_submenu.addAction(w_act)
                    self._widget_actions[wid] = w_act
                    self._actions.append(w_act)
            except Exception:
                logger.debug("Could not dynamically append external widget to tray", exc_info=True)

        for wid, act in self._widget_actions.items():
            meta = WIDGET_METADATA.get(wid, {})
            base_name = str(meta.get("name") or WIDGET_LABELS.get(wid, wid.replace("ext_", "").replace("_", " ").title()))
            slot = str(meta.get("slot", ""))
            st = states.get(wid, {})
            is_enabled = bool(st.get("enabled", True))
            is_visible = bool(st.get("visible", False))
            label = f"{base_name} ({slot})" if slot else base_name
            if not is_enabled:
                label = f"{base_name} (Disabled)"
            act.setText(label)
            act.setEnabled(is_enabled)
            act.setChecked(is_enabled and is_visible)

        if self._toggle_all_action is not None and callable(self._get_all_visible):
            try:
                self._toggle_all_action.setChecked(bool(self._get_all_visible()))
            except Exception:
                pass

    def setup(self) -> bool:
        """Create QSystemTrayIcon only when a QApplication exists and a tray is available."""
        try:
            from PySide6.QtCore import QCoreApplication
            from PySide6.QtGui import QAction, QIcon
            from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
        except Exception:
            return False

        app = QCoreApplication.instance()
        if not isinstance(app, QApplication):
            return False
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return False

        icon_path = AppPaths.BRANDING_DIR / "shapeless_logo.svg"
        if not icon_path.exists():
            icon_path = AppPaths.BRANDING_DIR / "shapeless_logo_mono.svg"
        if not icon_path.exists():
            icon_path = AppPaths.ICONS_DIR / "settings_gear.svg"
        icon = QIcon(str(icon_path)) if icon_path.exists() else QIcon()

        tray = QSystemTrayIcon(icon, app)
        tray.setToolTip("Shapeless (Click to open Settings)")
        menu = QMenu()
        menu.aboutToShow.connect(self.refresh_widgets)

        self._actions.clear()
        self._widget_actions.clear()

        # 1. Open Settings Hub (matches KRunner Desktop Action: Settings)
        act_settings = QAction(self._load_icon("settings_gear"), "Open Settings Hub", menu)
        act_settings.triggered.connect(lambda _checked=False: self._invoke("_on_open_settings"))
        menu.addAction(act_settings)
        self._actions.append(act_settings)

        # 2. Hover submenu: Display Widget -> quick individual display/toggle per widget
        widgets_menu = QMenu("Display Widget", menu)
        widgets_menu.setIcon(self._load_icon("expand"))
        widgets_menu.aboutToShow.connect(self.refresh_widgets)
        for wid in WIDGET_LABELS:
            meta = WIDGET_METADATA.get(wid, {})
            name = str(meta.get("name") or WIDGET_LABELS.get(wid, wid))
            slot = str(meta.get("slot", ""))
            icon_name = str(meta.get("icon", "sparkle"))
            label = f"{name} ({slot})" if slot else name
            w_act = QAction(self._load_icon(icon_name), label, widgets_menu)
            w_act.setCheckable(True)
            w_act.setChecked(False)
            w_act.triggered.connect(
                lambda _checked=False, target_wid=wid: self._invoke_toggle_widget(target_wid)
            )
            widgets_menu.addAction(w_act)
            self._widget_actions[wid] = w_act
            self._actions.append(w_act)
        menu.addMenu(widgets_menu)
        self._widgets_submenu = widgets_menu

        # 3. Toggle All Widgets
        act_toggle_all = QAction(self._load_icon("sparkle"), "Toggle All Widgets", menu)
        act_toggle_all.setCheckable(True)
        act_toggle_all.setChecked(False)
        act_toggle_all.triggered.connect(lambda _checked=False: self._invoke("_on_toggle_all"))
        menu.addAction(act_toggle_all)
        self._toggle_all_action = act_toggle_all
        self._actions.append(act_toggle_all)

        menu.addSeparator()

        # 4. System & KRunner maintenance shortcuts
        act_reload_kwin = QAction(self._load_icon("workshop_wrench"), "Reload KWin Tracker", menu)
        act_reload_kwin.triggered.connect(lambda _checked=False: self._invoke("_on_reload_kwin"))
        menu.addAction(act_reload_kwin)
        self._actions.append(act_reload_kwin)

        act_restart = QAction(self._load_icon("refresh"), "Restart Shapeless", menu)
        act_restart.triggered.connect(lambda _checked=False: self._invoke("_on_restart"))
        menu.addAction(act_restart)
        self._actions.append(act_restart)

        menu.addSeparator()

        # 5. Stop / Quit (matches KRunner Desktop Action: Stop)
        act_quit = QAction(self._load_icon("close"), "Stop Shapeless", menu)
        act_quit.triggered.connect(lambda _checked=False: self._invoke("_on_quit"))
        menu.addAction(act_quit)
        self._actions.append(act_quit)

        tray.activated.connect(
            lambda reason: self._invoke("_on_open_settings")
            if reason
            in (
                QSystemTrayIcon.ActivationReason.Trigger,
                QSystemTrayIcon.ActivationReason.DoubleClick,
            )
            else None
        )

        self._menu = menu
        self._tray = tray
        self.refresh_widgets()
        tray.setContextMenu(menu)
        tray.show()
        return True

    def teardown(self) -> None:
        if self._tray is not None:
            try:
                self._tray.hide()
                self._tray.deleteLater()
            except Exception:
                pass
            self._tray = None
        if self._menu is not None:
            try:
                self._menu.deleteLater()
            except Exception:
                pass
            self._menu = None
        self._widgets_submenu = None
        self._toggle_all_action = None
        self._widget_actions.clear()
        self._actions.clear()
