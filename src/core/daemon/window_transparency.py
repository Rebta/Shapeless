"""Smart multi-signal window transparency classifier for Wayland / KDE Plasma 6.

Distinguishes genuinely translucent/transparent windows (e.g. transparent terminals like
Kitty/Konsole/Alacritty/Ghostty, Darkly/Kvantum translucent KDE apps like Dolphin, windows
dimmed via KWin Alt+Scroll or KWin Window Rules, Electron apps with explicit translucency,
or Wayland surfaces reporting real KWin blur/alpha regions) from solid opaque apps (games,
opaque browsers, unconfigured Electron apps, video players) so live desktop wallpapers keep
running behind transparent windows while still pausing behind solid opaque ones.
"""
from __future__ import annotations

import configparser
import json
import logging
import os
from pathlib import Path
import re
import time
from typing import Any

logger = logging.getLogger(__name__)

# Apps that should NEVER be auto-marked transparent by global KDE/Qt theme heuristics
# (they can still be marked transparent if live KWin opacity < 0.99, Wayland blurRegion
# covers >= 10% of the window, or the user adds them to explicit `transparent_apps`).
_NEVER_THEME_TRANSPARENT_TOKENS: tuple[str, ...] = (
    "osu",
    "steam_app_",
    "gamescope",
    "wine",
    "proton",
    "lutris",
    "heroic",
    "minecraft",
    "retroarch",
    "yuzu",
    "ryujinx",
    "pcsx2",
    "rpcs3",
    ".exe",
    "mpv",
    "vlc",
    "haruna",
    "celluloid",
    "kodi",
    "smplayer",
    "obs",
    "chromium",
    "chrome",
    "helium",
    "firefox",
    "brave",
    "vivaldi",
    "edge",
    "opera",
    "zen",
    "librewolf",
    "electron",
    "discord",
    "vesktop",
    "equibop",
    "slack",
    "spotify",
    "code",
    "vscodium",
    "antigravity",
    "cursor",
    "obsidian",
    "steam",
)

# Native Qt / KDE apps that inherit Darkly / Lightly / Kvantum / KDE RGBA window translucency
_KDE_QT_APP_TOKENS: tuple[str, ...] = (
    "org.kde.",
    "dolphin",
    "konsole",
    "yakuake",
    "kate",
    "kwrite",
    "okular",
    "gwenview",
    "ark",
    "spectacle",
    "systemsettings",
    "plasma-systemmonitor",
    "kinfocenter",
    "kcalc",
    "kfind",
    "krunner",
    "discover",
    "filelight",
    "elisa",
    "ktorrent",
    "partitionmanager",
    "kwalletmanager",
    "kmenuedit",
    "kcharselect",
    "qbit",
    "qbittorrent",
    "keepassxc",
)

_KITTY_OPACITY_RE = re.compile(r"^\s*background_opacity\s+([0-9]*\.?[0-9]+)", re.IGNORECASE)
_KITTY_INCLUDE_RE = re.compile(r"^\s*(?:include|globinclude)\s+(.+?)\s*$", re.IGNORECASE)
_GHOSTTY_OPACITY_RE = re.compile(r"^\s*background-opacity\s*=\s*([0-9]*\.?[0-9]+)", re.IGNORECASE)
_ALACRITTY_OPACITY_RE = re.compile(r"^\s*opacity\s*[:=]\s*([0-9]*\.?[0-9]+)", re.IGNORECASE)
_WEZTERM_OPACITY_RE = re.compile(
    r"window_background_opacity\s*=\s*([0-9]*\.?[0-9]+)", re.IGNORECASE
)
_GLASSIT_ALPHA_RE = re.compile(r'"glassit\.alpha"\s*:\s*([0-9]+)', re.IGNORECASE)
_VIBRANCY_OPACITY_RE = re.compile(
    r'"(?:vscode_vibrancy\.opacity|apc\.electron\.opacity|background\.opacity)"\s*:\s*([0-9]*\.?[0-9]+)',
    re.IGNORECASE,
)
_VIBRANCY_ENABLED_RE = re.compile(
    r'"(?:vscode_vibrancy\.enabled|window\.vibrancy)"\s*:\s*true', re.IGNORECASE
)
_FIREFOX_TRANSPARENT_RE = re.compile(
    r'user_pref\(\s*"(?:widget\.transparent-windows|zen\.theme\.acrylic-elements|browser\.tabs\.allow_transparent_browser)"\s*,\s*true\s*\)',
    re.IGNORECASE,
)


def is_entry_transparent(entry: dict[str, Any]) -> bool:
    """Return True if a window/fullscreen dict represents a transparent window."""
    if not isinstance(entry, dict):
        return False
    if bool(entry.get("is_transparent")):
        return True
    raw_op = entry.get("opacity", 1.0)
    try:
        if float(raw_op) < 0.99:
            return True
    except (TypeError, ValueError):
        pass
    return False


def _read_ini_tolerant(path: Path) -> configparser.ConfigParser | None:
    if not path.is_file():
        return None
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str  # preserve case
    try:
        raw = path.read_text(encoding="utf-8", errors="ignore")
        # Handle KDE files with top-level keys before the first [Section]
        lines = raw.splitlines()
        out_lines: list[str] = []
        seen_section = False
        for line in lines:
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                seen_section = True
                out_lines.append(line)
            elif not seen_section and "=" in line and not s.startswith(("#", ";")):
                if not out_lines or out_lines[0] != "[__ROOT__]":
                    out_lines.insert(0, "[__ROOT__]")
                out_lines.append(line)
            else:
                out_lines.append(line)
        cp.read_string("\n".join(out_lines))
        return cp
    except Exception:
        return None


def _parse_float(val: Any, default: float) -> float:
    try:
        return float(str(val).strip())
    except (TypeError, ValueError):
        return default


def _parse_int(val: Any, default: int) -> int:
    try:
        return int(float(str(val).strip()))
    except (TypeError, ValueError):
        return default


def _parse_bool(val: Any, default: bool = False) -> bool:
    s = str(val or "").strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    return default


def _normalize_tokens(entry: dict[str, Any]) -> list[str]:
    vals = (
        str(entry.get("resource_class") or ""),
        str(entry.get("resource_name") or ""),
        str(entry.get("desktop_file") or ""),
        str(entry.get("app") or ""),
    )
    tokens: list[str] = []
    for raw in vals:
        s = raw.strip().lower()
        if not s:
            continue
        if s not in tokens:
            tokens.append(s)
        if s.endswith(".desktop"):
            stem = s[:-8]
            if stem and stem not in tokens:
                tokens.append(stem)
        if "." in s:
            last = s.rsplit(".", 1)[-1]
            if last and last not in tokens:
                tokens.append(last)
    return tokens


def _matches_any_token(window_tokens: list[str], target_tokens: set[str] | tuple[str, ...]) -> bool:
    if not window_tokens or not target_tokens:
        return False
    for wt in window_tokens:
        for tt in target_tokens:
            if not tt:
                continue
            if wt == tt or tt in wt:
                return True
    return False


class WindowTransparencyClassifier:
    """Classifies visible windows as opaque vs translucent using live compositor & config signals."""

    def __init__(
        self,
        *,
        home_dir: Path | None = None,
        refresh_interval_s: float = 5.0,
    ) -> None:
        self._home = Path(home_dir) if home_dir is not None else Path.home()
        self._refresh_interval_s = max(0.25, float(refresh_interval_s))
        self._last_scan_mono: float = 0.0
        self._config_transparent_tokens: set[str] = set()
        self._global_qt_translucent: bool = False
        self._qt_opaque_exclusions: set[str] = set()
        self._user_transparent_tokens: set[str] = set()
        self._user_opaque_tokens: set[str] = set()

    def set_user_overrides(
        self,
        *,
        transparent_apps: list[str] | tuple[str, ...] | None = None,
        opaque_apps: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        self._user_transparent_tokens = {
            str(x).strip().lower() for x in (transparent_apps or []) if str(x).strip()
        }
        self._user_opaque_tokens = {
            str(x).strip().lower() for x in (opaque_apps or []) if str(x).strip()
        }

    def refresh_if_stale(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and self._last_scan_mono > 0.0 and (now - self._last_scan_mono) < self._refresh_interval_s:
            return
        self._last_scan_mono = now
        self._scan_system_configs()

    # ------------------------------------------------------------------
    # Live User Config Inspection (Zero Guesswork)
    # ------------------------------------------------------------------
    def _scan_system_configs(self) -> None:
        tokens: set[str] = set()
        global_qt_translucent = False
        qt_opaque_excl: set[str] = set()

        cfg_dir = self._home / ".config"
        data_dir = self._home / ".local" / "share"

        # 1. KWin Window Rules (~/.config/kwinrulesrc)
        self._inspect_kwin_rules(cfg_dir / "kwinrulesrc", tokens)

        # 2. KWin explicit whitelist blur rules (~/.config/kwinrc)
        self._inspect_kwinrc(cfg_dir / "kwinrc", tokens)

        # 3. Terminals: only mark transparent if THEIR actual config sets opacity < 0.99
        if self._kitty_is_transparent(cfg_dir / "kitty" / "kitty.conf"):
            tokens.add("kitty")
        if self._konsole_is_transparent(cfg_dir / "konsolerc", data_dir / "konsole"):
            tokens.update(("konsole", "org.kde.konsole", "yakuake", "org.kde.yakuake"))
        if self._alacritty_is_transparent(cfg_dir / "alacritty"):
            tokens.add("alacritty")
        if self._ghostty_is_transparent(cfg_dir / "ghostty" / "config"):
            tokens.update(("ghostty", "com.mitchellh.ghostty"))
        if self._wezterm_is_transparent(cfg_dir / "wezterm" / "wezterm.lua", self._home / ".wezterm.lua"):
            tokens.update(("wezterm", "org.wezfurlong.wezterm"))
        if self._foot_is_transparent(cfg_dir / "foot" / "foot.ini"):
            tokens.update(("foot", "footclient"))

        # 4. KDE Widget Styles & Color Scheme Translucency (Darkly / Lightly / Kvantum / RGBA)
        qt_global, qt_specific, qt_excl = self._inspect_kde_style_translucency(cfg_dir, data_dir)
        global_qt_translucent = qt_global
        tokens.update(qt_specific)
        qt_opaque_excl.update(qt_excl)

        # 5. Electron / Chat / Editor / Browser explicit transparency settings
        if self._vesktop_is_transparent(cfg_dir / "vesktop" / "settings.json"):
            tokens.add("vesktop")
        if self._vesktop_is_transparent(cfg_dir / "equibop" / "settings.json"):
            tokens.add("equibop")
        if self._obsidian_is_transparent(cfg_dir / "obsidian" / "obsidian.json"):
            tokens.add("obsidian")
        for app_dir, cls_tok in (
            ("Code", "code"),
            ("VSCodium", "vscodium"),
            ("Antigravity", "antigravity"),
            ("Cursor", "cursor"),
        ):
            if self._vscode_family_is_transparent(cfg_dir / app_dir / "User" / "settings.json"):
                tokens.add(cls_tok)
        if self._zen_or_firefox_is_transparent(self._home / ".zen"):
            tokens.add("zen")

        self._config_transparent_tokens = tokens
        self._global_qt_translucent = global_qt_translucent
        self._qt_opaque_exclusions = qt_opaque_excl

    def _inspect_kwin_rules(self, path: Path, tokens: set[str]) -> None:
        cp = _read_ini_tolerant(path)
        if cp is None:
            return
        for sec in cp.sections():
            if sec in ("General", "__ROOT__"):
                continue
            if not _parse_bool(cp.get(sec, "Enabled", fallback="true"), True):
                continue
            op_act_rule = _parse_int(cp.get(sec, "opacityactiverule", fallback="0"), 0)
            op_inact_rule = _parse_int(cp.get(sec, "opacityinactiverule", fallback="0"), 0)
            op_act = _parse_int(cp.get(sec, "opacityactive", fallback="100"), 100)
            op_inact = _parse_int(cp.get(sec, "opacityinactive", fallback="100"), 100)
            is_op_rule = (op_act_rule in (2, 3, 4, 5) and op_act < 99) or (
                op_inact_rule in (2, 3, 4, 5) and op_inact < 99
            )
            if not is_op_rule:
                continue
            wmclass = cp.get(sec, "wmclass", fallback="").strip().lower()
            for part in re.split(r"[\s,;|]+", wmclass):
                clean = part.strip()
                if clean and clean not in (".*", "*"):
                    tokens.add(clean)

    def _inspect_kwinrc(self, path: Path, tokens: set[str]) -> None:
        cp = _read_ini_tolerant(path)
        if cp is None:
            return
        # Only whitelist mode (`BlurMatching=true`) explicitly forces blur on named app classes.
        # (`BlurNonMatching=true` blurs only surfaces that themselves supply alpha!)
        glass_on = _parse_bool(cp.get("Plugins", "glassEnabled", fallback="false"), False)
        bb_on = _parse_bool(cp.get("Plugins", "better_blur_dxEnabled", fallback="false"), False)
        for sec, enabled in (("Effect-blurplus", glass_on), ("Effect-better-blur-dx", bb_on)):
            if not enabled or not cp.has_section(sec):
                continue
            if not _parse_bool(cp.get(sec, "BlurMatching", fallback="false"), False):
                continue
            raw_cls = cp.get(sec, "WindowClasses", fallback="")
            raw_cls = raw_cls.replace("\\n", "\n")
            for line in re.split(r"[\n,;]+", raw_cls):
                tok = line.strip().lower()
                if tok and tok not in ("class1", "class2", "class3", "smart-widgets"):
                    tokens.add(tok)

    def _kitty_is_transparent(self, conf_path: Path, _depth: int = 0) -> bool:
        if _depth > 4 or not conf_path.is_file():
            return False
        opacity = 1.0
        try:
            text = conf_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            m_inc = _KITTY_INCLUDE_RE.match(s)
            if m_inc:
                inc_raw = m_inc.group(1).strip().strip('"').strip("'")
                inc_path = (conf_path.parent / inc_raw).expanduser()
                if inc_path.is_file() and self._kitty_is_transparent(inc_path, _depth + 1):
                    opacity = min(opacity, 0.5)
                continue
            m_op = _KITTY_OPACITY_RE.match(s)
            if m_op:
                opacity = _parse_float(m_op.group(1), 1.0)
        return opacity < 0.99

    def _konsole_is_transparent(self, konsolerc: Path, konsole_data: Path) -> bool:
        cp = _read_ini_tolerant(konsolerc)
        profile_name = ""
        if cp is not None:
            profile_name = cp.get("Desktop Entry", "DefaultProfile", fallback="").strip()
        profile_paths: list[Path] = []
        if profile_name:
            profile_paths.append(konsole_data / profile_name)
            if not profile_name.endswith(".profile"):
                profile_paths.append(konsole_data / f"{profile_name}.profile")
        if konsole_data.is_dir():
            for p in sorted(konsole_data.glob("*.profile")):
                if p not in profile_paths:
                    profile_paths.append(p)

        scheme_name = ""
        for pp in profile_paths:
            pcp = _read_ini_tolerant(pp)
            if pcp is not None:
                sn = pcp.get("Appearance", "ColorScheme", fallback="").strip()
                if sn:
                    scheme_name = sn
                    break
        if not scheme_name:
            return False

        scheme_candidates = [
            konsole_data / f"{scheme_name}.colorscheme",
            Path("/usr/share/konsole") / f"{scheme_name}.colorscheme",
        ]
        for sc in scheme_candidates:
            scp = _read_ini_tolerant(sc)
            if scp is None:
                continue
            op = _parse_float(scp.get("General", "Opacity", fallback="1.0"), 1.0)
            if op < 0.99:
                return True
        return False

    def _alacritty_is_transparent(self, alacritty_dir: Path) -> bool:
        for fname in ("alacritty.toml", "alacritty.yml", "alacritty.yaml"):
            p = alacritty_dir / fname
            if not p.is_file():
                continue
            try:
                for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                    s = line.strip()
                    if not s or s.startswith("#"):
                        continue
                    m = _ALACRITTY_OPACITY_RE.match(s)
                    if m and _parse_float(m.group(1), 1.0) < 0.99:
                        return True
            except OSError:
                continue
        return False

    def _ghostty_is_transparent(self, conf_path: Path) -> bool:
        if not conf_path.is_file():
            return False
        opacity = 1.0
        try:
            for line in conf_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                m = _GHOSTTY_OPACITY_RE.match(s)
                if m:
                    opacity = _parse_float(m.group(1), 1.0)
        except OSError:
            return False
        return opacity < 0.99

    def _wezterm_is_transparent(self, *paths: Path) -> bool:
        for p in paths:
            if not p.is_file():
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for m in _WEZTERM_OPACITY_RE.finditer(text):
                if _parse_float(m.group(1), 1.0) < 0.99:
                    return True
        return False

    def _foot_is_transparent(self, conf_path: Path) -> bool:
        cp = _read_ini_tolerant(conf_path)
        if cp is None:
            return False
        return _parse_float(cp.get("colors", "alpha", fallback="1.0"), 1.0) < 0.99

    def _inspect_kde_style_translucency(
        self, cfg_dir: Path, data_dir: Path
    ) -> tuple[bool, set[str], set[str]]:
        global_qt = False
        specific: set[str] = set()
        opaque_excl: set[str] = set()

        kde_cp = _read_ini_tolerant(cfg_dir / "kdeglobals")
        style_low = ""
        if kde_cp is not None:
            style_low = kde_cp.get("KDE", "widgetStyle", fallback="").strip().lower()
            # Check if KDE color scheme itself embeds RGBA window/view background alpha < 250
            for sec in ("Colors:Window", "Colors:View"):
                bg = kde_cp.get(sec, "BackgroundNormal", fallback="").strip()
                parts = [p.strip() for p in bg.split(",") if p.strip()]
                if len(parts) == 4 and _parse_int(parts[3], 255) < 250:
                    global_qt = True

        # Darkly / Lightly Qt widget style translucency
        if style_low in ("darkly", "lightly") or (cfg_dir / "darklyrc").is_file() or (cfg_dir / "lightlyrc").is_file():
            rc_name = "lightlyrc" if style_low == "lightly" else "darklyrc"
            rc = _read_ini_tolerant(cfg_dir / rc_name)
            if rc is not None and rc.has_section("Style"):
                dolphin_view = _parse_int(rc.get("Style", "DolphinViewOpacity", fallback="100"), 100)
                dolphin_side = _parse_int(rc.get("Style", "DolphinSidebarOpacity", fallback="100"), 100)
                if dolphin_view < 99 or dolphin_side < 99:
                    specific.update(("dolphin", "org.kde.dolphin"))
                win_op = _parse_int(rc.get("Style", "WindowOpacity", fallback="100"), 100)
                bg_op = _parse_int(rc.get("Style", "BackgroundOpacity", fallback="100"), 100)
                if win_op < 99 or bg_op < 99:
                    global_qt = True

        # Kvantum Qt theme translucency
        if style_low == "kvantum" or style_low.startswith("kvantum"):
            kv_main = _read_ini_tolerant(cfg_dir / "Kvantum" / "kvantum.kvconfig")
            theme_name = kv_main.get("General", "theme", fallback="").strip() if kv_main else ""
            if theme_name:
                for base in (cfg_dir / "Kvantum", data_dir / "Kvantum", Path("/usr/share/Kvantum")):
                    t_file = base / theme_name / f"{theme_name}.kvconfig"
                    t_cp = _read_ini_tolerant(t_file)
                    if t_cp is None:
                        continue
                    translucent = _parse_bool(t_cp.get("General", "translucent_windows", fallback="false"), False)
                    reduce_op = _parse_int(t_cp.get("General", "reduce_window_opacity", fallback="0"), 0)
                    if translucent and reduce_op > 0:
                        global_qt = True
                    raw_op = t_cp.get("General", "opaque", fallback="")
                    for tok in re.split(r"[,;\s]+", raw_op):
                        c = tok.strip().lower()
                        if c:
                            opaque_excl.add(c)
                    break

        return (global_qt, specific, opaque_excl)

    def _vesktop_is_transparent(self, path: Path) -> bool:
        if not path.is_file():
            return False
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            return False
        if not isinstance(data, dict):
            return False
        opt = data.get("transparencyOption")
        if isinstance(opt, bool):
            return opt
        if isinstance(opt, str):
            return opt.strip().lower() not in ("", "none", "off", "false")
        return False

    def _obsidian_is_transparent(self, path: Path) -> bool:
        if not path.is_file():
            return False
        try:
            data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            return False
        vaults = data.get("vaults") if isinstance(data, dict) else None
        if not isinstance(vaults, dict):
            return False
        for v in vaults.values():
            if not isinstance(v, dict):
                continue
            vpath = str(v.get("path") or "").strip()
            if not vpath:
                continue
            app_json = Path(vpath) / ".obsidian" / "appearance.json"
            if not app_json.is_file():
                continue
            try:
                ad = json.loads(app_json.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(ad, dict) and bool(ad.get("translucency", False)):
                    return True
            except Exception:
                continue
        return False

    def _vscode_family_is_transparent(self, settings_path: Path) -> bool:
        if not settings_path.is_file():
            return False
        try:
            raw = settings_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False
        m_g = _GLASSIT_ALPHA_RE.search(raw)
        if m_g and _parse_int(m_g.group(1), 255) < 252:
            return True
        m_v = _VIBRANCY_OPACITY_RE.search(raw)
        if m_v and _parse_float(m_v.group(1), 1.0) < 0.99:
            return True
        if _VIBRANCY_ENABLED_RE.search(raw):
            return True
        return False

    def _zen_or_firefox_is_transparent(self, profile_root: Path) -> bool:
        if not profile_root.is_dir():
            return False
        for prefs_name in ("user.js", "prefs.js"):
            for p in profile_root.glob(f"*/{prefs_name}"):
                try:
                    raw = p.read_text(encoding="utf-8", errors="ignore")
                    if _FIREFOX_TRANSPARENT_RE.search(raw):
                        return True
                except OSError:
                    continue
        return False

    # ------------------------------------------------------------------
    # Per-Window Classification
    # ------------------------------------------------------------------
    def classify_window(
        self,
        entry: dict[str, Any],
        *,
        compositor_state: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        """Return ``(is_transparent, reason)`` for a single visible KWin window entry."""
        self.refresh_if_stale()
        win_tokens = _normalize_tokens(entry)

        # 1. Layer 1: Live KWin compositor window opacity (< 0.99, e.g. Alt+Wheel / KWin rule)
        try:
            op = float(entry.get("opacity", 1.0))
        except (TypeError, ValueError):
            op = 1.0
        if op < 0.99:
            return (True, "window_opacity")

        # 2. Explicit user overrides (always respected when opacity == 1.0)
        if self._user_opaque_tokens and _matches_any_token(win_tokens, self._user_opaque_tokens):
            return (False, "user_opaque_override")
        if self._user_transparent_tokens and _matches_any_token(win_tokens, self._user_transparent_tokens):
            return (True, "user_transparent_override")

        # 3. Layer 2: Live Wayland Surface ground truth from shapeless_glass KWin plugin (v1.3+)
        if isinstance(compositor_state, dict) and compositor_state:
            c_op = _parse_float(compositor_state.get("opacity", 1.0), 1.0)
            c_alpha_mul = _parse_float(compositor_state.get("alpha_multiplier", 1.0), 1.0)
            c_has_alpha = bool(compositor_state.get("has_alpha", True))
            c_blur_ratio = _parse_float(compositor_state.get("blur_ratio", 0.0), 0.0)
            c_opaque_ratio = _parse_float(compositor_state.get("opaque_ratio", 0.0), 0.0)
            if c_op < 0.99 or c_alpha_mul < 0.99:
                return (True, "compositor_opacity")
            if c_blur_ratio >= 0.10:
                return (True, "wayland_blur_region")
            if not c_has_alpha:
                return (False, "buffer_no_alpha")
            if c_opaque_ratio >= 0.85:
                return (False, "wayland_opaque_region")

        # 4. Layer 3: Smart live config inspection (exact app settings on this machine)
        if _matches_any_token(win_tokens, self._config_transparent_tokens):
            return (True, "app_config")

        # 5. Global KDE/Qt theme translucency (strictly guarded against games/browsers/Electron)
        if self._global_qt_translucent:
            if not _matches_any_token(win_tokens, _NEVER_THEME_TRANSPARENT_TOKENS) and not _matches_any_token(
                win_tokens, self._qt_opaque_exclusions
            ):
                if _matches_any_token(win_tokens, _KDE_QT_APP_TOKENS):
                    return (True, "kde_theme_translucent")

        return (False, "opaque")

    def annotate_entries(
        self,
        entries: list[dict[str, Any]],
        *,
        compositor_map: dict[str, dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Attach ``is_transparent`` and ``transparency_reason`` to each window entry."""
        self.refresh_if_stale()
        cmap = compositor_map if isinstance(compositor_map, dict) else {}
        out: list[dict[str, Any]] = []
        for raw in entries:
            item = dict(raw)
            if bool(item.get("is_desktop")) or bool(item.get("self_window")):
                out.append(item)
                continue
            wid = str(item.get("id") or "")
            is_trans, reason = self.classify_window(item, compositor_state=cmap.get(wid))
            item["is_transparent"] = is_trans
            item["transparency_reason"] = reason
            out.append(item)
        return out
