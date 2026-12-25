"""Backend service and QML bridge for the 6-sheet Shapeless First-Run Setup Wizard."""
from __future__ import annotations

import asyncio
import copy
import logging
import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from core.packages.widget_manager import (
    CORE_WIDGET_IDS,
    OPTIONAL_OFFICIAL_WIDGETS,
    WidgetPackageManager,
)
from core.paths import AppPaths
from core.system.hardware_profiler import (
    HardwareProfile,
    TierEvaluation,
    check_agy_cli,
    check_kwin_environment,
    evaluate_ai_tiers,
    probe_hardware,
    test_agy_connection,
)
from core.themes.registry import ThemeRegistry
from widgets.w09_settings_hub.config_store import (
    ANCHOR_ZONE_LABELS,
    ANCHOR_ZONE_ORDER,
    LAYOUT_PRESETS,
    STYLE_PRESET_KEYS,
    UI_STYLE_IDS,
    UI_STYLE_METADATA,
    WIDGET_METADATA,
    ConfigStore,
    build_default_style_presets,
    compute_effective_inner_radius_scale,
    is_ai_features_enabled,
    spot_key,
    validate_and_normalize_config,
)

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)


class SetupWizardBridge(QObject):
    """Qt/QML bridge powering all 6 sheets of SetupWizard.qml."""

    stateChanged = Signal()
    appearancePreviewChanged = Signal("QVariantMap")
    setupFinished = Signal(bool)  # True = completed, False = skipped/cancelled

    def __init__(self, owner: "SetupWizardService", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._owner = owner

    # -- Sheet 1: Environment & Basics -------------------------------------

    @Property("QVariantMap", notify=stateChanged)
    def envInfo(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._owner.env_info)

    @Property(bool, notify=stateChanged)
    def pluginInstallBusy(self) -> bool:  # noqa: N802
        return self._owner.plugin_install_busy

    @Property(str, notify=stateChanged)
    def pluginInstallStatus(self) -> str:  # noqa: N802
        return self._owner.plugin_install_status

    @Property(bool, notify=stateChanged)
    def extensionConnected(self) -> bool:  # noqa: N802
        return self._owner.extension_connected

    @Slot()
    def refreshEnvironment(self) -> None:  # noqa: N802
        self._owner.refresh_environment()

    @Slot(bool)
    def installKwinPlugin(self, with_hook: bool = True) -> None:  # noqa: N802
        self._owner.schedule(self._owner.install_kwin_plugin(with_hook=bool(with_hook)))

    @Slot()
    def openExtensionFolder(self) -> None:  # noqa: N802
        ext_dir = AppPaths.extensions_dir()
        if ext_dir.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(ext_dir)))

    @Slot(bool)
    def setAutostart(self, enabled: bool) -> None:  # noqa: N802
        self._owner.set_autostart(bool(enabled))

    # -- Sheet 2: Hardware Profiler & AI Tiers -----------------------------

    @Property("QVariantMap", notify=stateChanged)
    def hardwareInfo(self) -> dict[str, Any]:  # noqa: N802
        return self._owner.hardware.to_dict()

    @Property("QVariantList", notify=stateChanged)
    def aiTiers(self) -> list[dict[str, Any]]:  # noqa: N802
        return [t.to_dict() for t in self._owner.ai_tiers]

    @Property(bool, notify=stateChanged)
    def aiFeaturesEnabled(self) -> bool:  # noqa: N802
        return is_ai_features_enabled(self._owner.config)

    @Property(str, notify=stateChanged)
    def selectedAiTier(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"].get("ai_tier", "none"))

    @Property(bool, notify=stateChanged)
    def cloudOffloadEnabled(self) -> bool:  # noqa: N802
        return bool(self._owner.config["ai_companion"].get("cloud_offload_enabled", False))

    @Property(str, notify=stateChanged)
    def agyCliTemplate(self) -> str:  # noqa: N802
        return str(self._owner.config["ai_companion"].get("agy_cli_template", ""))

    @Property("QVariantMap", notify=stateChanged)
    def agyStatus(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._owner.agy_status)

    @Slot(bool)
    def setAiFeaturesEnabled(self, enabled: bool) -> None:  # noqa: N802
        self._owner.set_ai_features_enabled(bool(enabled))

    @Slot(str)
    def selectAiTier(self, tier_id: str) -> None:  # noqa: N802
        self._owner.select_ai_tier(tier_id)

    @Slot(bool)
    def setCloudOffloadEnabled(self, enabled: bool) -> None:  # noqa: N802
        self._owner.set_cloud_offload(bool(enabled))

    @Slot(str)
    def setAgyCliTemplate(self, tmpl: str) -> None:  # noqa: N802
        self._owner.set_agy_cli_template(tmpl)

    @Slot()
    def testAgyBridge(self) -> None:  # noqa: N802
        self._owner.schedule(self._owner.run_agy_test())

    @Slot()
    def openAgyTerminal(self) -> None:  # noqa: N802
        self._owner.open_agy_terminal()

    # -- Sheet 3: Theme Presets & Quick Style ------------------------------

    @Property("QVariantList", constant=True)
    def availableUiStyles(self) -> list[dict[str, str]]:  # noqa: N802
        return [dict(m) for m in UI_STYLE_METADATA]

    @Property(str, notify=stateChanged)
    def uiStyle(self) -> str:  # noqa: N802
        return str(self._owner.config["appearance"].get("ui_style", "tactile_soft"))

    @Property(int, notify=stateChanged)
    def wallpaperRadiusPx(self) -> int:  # noqa: N802
        return int(self._owner.config["appearance"].get("wallpaper_radius_px", 25))

    @Property(float, notify=stateChanged)
    def innerRadiusScale(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("inner_radius_scale", -1.0))

    @Property(float, notify=stateChanged)
    def effectiveInnerRadiusScale(self) -> float:  # noqa: N802
        app = self._owner.config["appearance"]
        return compute_effective_inner_radius_scale(
            app.get("wallpaper_radius_px", 25),
            app.get("inner_radius_scale", -1.0),
        )

    @Property(bool, notify=stateChanged)
    def neuroEdgeEnabled(self) -> bool:  # noqa: N802
        return bool(self._owner.config["appearance"].get("neuro_edge_enabled", False))

    @Property(float, notify=stateChanged)
    def neuroEdgeIntensity(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("neuro_edge_intensity", 0.55))

    @Property(float, notify=stateChanged)
    def surfaceOpacity(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("surface_opacity", 0.22))

    @Property(float, notify=stateChanged)
    def bgBlur(self) -> float:  # noqa: N802
        return float(self._owner.config["appearance"].get("bg_blur", 0.12))

    @Property(str, notify=stateChanged)
    def accentOverrideHex(self) -> str:  # noqa: N802
        return str(self._owner.config["appearance"].get("accent_override_hex", ""))

    @Property(str, notify=stateChanged)
    def surfaceColorHex(self) -> str:  # noqa: N802
        return str(self._owner.config["appearance"].get("surface_color_hex", "#141c28"))

    @Slot(str, "QVariant")
    def setAppearanceParam(self, key: str, value: Any) -> None:  # noqa: N802
        self._owner.set_appearance_param(key, value)

    @Slot(int)
    def applyQuickCorner(self, px: int) -> None:  # noqa: N802
        self._owner.set_appearance_param("wallpaper_radius_px", int(px))
        self._owner.set_appearance_param("inner_radius_scale", -1.0)

    # -- Sheet 4: Widgets & Layout Presets ---------------------------------

    @Property(str, notify=stateChanged)
    def layoutPreset(self) -> str:  # noqa: N802
        return str(self._owner.config.get("layout_preset", "dev"))

    @Property("QVariantList", notify=stateChanged)
    def widgetEntries(self) -> list[dict[str, Any]]:  # noqa: N802
        return self._owner.build_widget_entries()

    @Property("QVariantMap", notify=stateChanged)
    def zoneGroups(self) -> dict[str, bool]:  # noqa: N802
        return dict(self._owner.config.get("zone_groups", {}))

    @Slot(str)
    def applyLayoutPreset(self, preset_id: str) -> None:  # noqa: N802
        self._owner.apply_layout_preset(preset_id)

    @Slot(str, bool)
    def setWidgetEnabled(self, widget_id: str, enabled: bool) -> None:  # noqa: N802
        self._owner.set_widget_enabled(widget_id, bool(enabled))

    @Slot(str, str)
    def setWidgetAnchor(self, widget_id: str, zone: str) -> None:  # noqa: N802
        self._owner.set_widget_anchor(widget_id, zone)

    @Slot(str)
    def toggleZoneGrouped(self, zone: str) -> None:  # noqa: N802
        self._owner.toggle_zone_grouped(zone)

    # -- Sheet 5: Hotspots & Shortcuts -------------------------------------

    @Property(int, notify=stateChanged)
    def hotspotDwellMs(self) -> int:  # noqa: N802
        return int(self._owner.config["spatial_rules"].get("hotspot_dwell_ms", 140))

    @Property(bool, notify=stateChanged)
    def fullscreenGamingHide(self) -> bool:  # noqa: N802
        return bool(self._owner.config["spatial_rules"].get("fullscreen_gaming_hide", True))

    @Property(bool, notify=stateChanged)
    def disableHotspotsInFullscreen(self) -> bool:  # noqa: N802
        return bool(self._owner.config["spatial_rules"].get("disable_hotspots_in_fullscreen", True))

    @Property(bool, notify=stateChanged)
    def autoTuckEnabled(self) -> bool:  # noqa: N802
        return bool(self._owner.config["spatial_rules"].get("auto_tuck_enabled", True))

    @Property(bool, notify=stateChanged)
    def autoMiniOnOverlap(self) -> bool:  # noqa: N802
        return bool(self._owner.config["spatial_rules"].get("auto_mini_on_overlap", True))

    @Property("QVariantList", notify=stateChanged)
    def keybindEntries(self) -> list[dict[str, str]]:  # noqa: N802
        return self._owner.build_keybind_entries()

    @Slot(str, "QVariant")
    def setSpatialRule(self, key: str, value: Any) -> None:  # noqa: N802
        self._owner.set_spatial_rule(key, value)

    # -- Sheet 6: Dynamic Connected APIs -----------------------------------

    @Property("QVariantList", notify=stateChanged)
    def activeApiCards(self) -> list[dict[str, Any]]:  # noqa: N802
        return self._owner.build_active_api_cards()

    @Property(str, notify=stateChanged)
    def statusBanner(self) -> str:  # noqa: N802
        return self._owner.status_banner

    @Slot(str, str, str, bool)
    def saveApiField(self, widget_id: str, field_key: str, value: str, is_secret: bool) -> None:  # noqa: N802
        self._owner.schedule(
            self._owner.save_api_field(widget_id, field_key, value, bool(is_secret))
        )

    @Slot(str)
    def openExternalUrl(self, url: str) -> None:  # noqa: N802
        clean = str(url or "").strip()
        if clean.startswith(("https://", "http://")):
            QDesktopServices.openUrl(QUrl(clean))

    # -- Wizard Completion -------------------------------------------------

    @Slot()
    def finishSetup(self) -> None:  # noqa: N802
        self._owner.finish_setup(completed=True)

    @Slot()
    def skipSetup(self) -> None:  # noqa: N802
        self._owner.finish_setup(completed=False)


class SetupWizardService:
    """Coordinator for the 6-sheet guided setup wizard."""

    def __init__(
        self,
        daemon: "CoreDaemon | None" = None,
        config_path: Path | None = None,
        hardware_override: HardwareProfile | None = None,
        packages_root: Path | None = None,
        themes_root: Path | None = None,
        on_finish: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.daemon = daemon
        self.store = ConfigStore(daemon=daemon, config_path=config_path)
        self.config: dict[str, Any] = self.store.load()
        self.pkg_mgr = WidgetPackageManager(packages_root=packages_root)
        self.theme_reg = ThemeRegistry(themes_root=themes_root)
        self._on_finish = on_finish

        self.hardware: HardwareProfile = hardware_override or probe_hardware()
        self.ai_tiers: list[TierEvaluation] = evaluate_ai_tiers(self.hardware)
        self.env_info: dict[str, Any] = check_kwin_environment()
        self.plugin_install_busy: bool = False
        self.plugin_install_status: str = ""
        self.extension_connected: bool = False
        self.status_banner: str = ""

        # Clamp initial selected AI tier to highest unlocked tier if current is locked
        cur_tier = str(self.config["ai_companion"].get("ai_tier", "none"))
        tier_map = {t.tier_id: t for t in self.ai_tiers}
        if cur_tier not in tier_map or not tier_map[cur_tier].available:
            rec = next((t for t in self.ai_tiers if t.recommended), self.ai_tiers[0])
            self._apply_tier_values(rec)

        self.agy_status: dict[str, Any] = {
            **check_agy_cli(self.config["ai_companion"].get("agy_cli_template", "agy -p {prompt}")),
            "test_ok": False,
            "test_message": "",
            "testing": False,
        }
        self.bridge = SetupWizardBridge(self)

    def schedule(self, coro: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            asyncio.run(coro)

    def refresh_environment(self) -> None:
        self.env_info = check_kwin_environment()
        self.agy_status.update(
            check_agy_cli(self.config["ai_companion"].get("agy_cli_template", "agy -p {prompt}"))
        )
        self.bridge.stateChanged.emit()

    async def install_kwin_plugin(self, *, with_hook: bool = True) -> dict[str, Any]:
        script = AppPaths.PROJECT_ROOT / "scripts" / "install_kwin_glass_plugin.sh"
        if not script.is_file():
            self.plugin_install_status = "Installer script missing."
            self.bridge.stateChanged.emit()
            return {"ok": False, "error": self.plugin_install_status}
        self.plugin_install_busy = True
        self.plugin_install_status = "Installing build deps & compiling KWin 6 Liquid Glass plugin (approve Polkit prompt if shown)..."
        self.bridge.stateChanged.emit()
        args = [str(script), "--install-deps"]
        if with_hook and self.env_info.get("has_pacman"):
            args.append("--with-hook")
        log_path = AppPaths.user_data_dir() / "kwin_plugin_build.log"
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            out_b, _ = await asyncio.wait_for(proc.communicate(), timeout=300.0)
            out_txt = out_b.decode("utf-8", errors="replace").strip()
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_path.write_text(out_txt + "\n", encoding="utf-8")
            except OSError:
                pass
            ok = proc.returncode == 0
            if ok and self.env_info.get("kwin_version"):
                stamp = AppPaths.user_data_dir() / "kwin_abi.stamp"
                stamp.parent.mkdir(parents=True, exist_ok=True)
                stamp.write_text(str(self.env_info["kwin_version"]), encoding="utf-8")
            if ok:
                self.plugin_install_status = "KWin Liquid Glass plugin installed and loaded!"
            else:
                lines = [ln.strip() for ln in out_txt.splitlines() if ln.strip()]
                best = ""
                for ln in reversed(lines):
                    low = ln.lower()
                    if any(k in low for k in ("error:", "cmake error", "fatal error", "could not find", "dismissed", "not authorized", "permission denied")):
                        best = ln
                        break
                if not best and lines:
                    best = lines[-1]
                self.plugin_install_status = (
                    f"Install failed (exit {proc.returncode}): {best or 'see logs'} (full log: {log_path})"
                )
        except Exception as exc:
            ok = False
            self.plugin_install_status = f"Install error: {exc}"
        finally:
            self.plugin_install_busy = False
            self.env_info = check_kwin_environment()
            self.bridge.stateChanged.emit()
        return {"ok": ok, "status": self.plugin_install_status}

    def set_autostart(self, enabled: bool) -> bool:
        autostart_dir = Path.home() / ".config" / "autostart"
        desktop_file = autostart_dir / "shapeless.desktop"
        if enabled:
            autostart_dir.mkdir(parents=True, exist_ok=True)
            launcher = shutil.which("shapeless") or str(
                AppPaths.PROJECT_ROOT / "scripts" / "launch_smart_widgets.sh"
            )
            icon_path = AppPaths.BRANDING_DIR / "shapeless_logo.svg"
            desktop_file.write_text(
                "[Desktop Entry]\n"
                "Type=Application\n"
                "Name=Shapeless\n"
                "Comment=Liquid Glass & Neumorphic Desktop Widgets for KDE Plasma 6\n"
                f"Exec={launcher}\n"
                f"Icon={icon_path}\n"
                "Terminal=false\n"
                "Categories=Utility;DesktopSettings;\n"
                "X-KDE-autostart-phase=2\n",
                encoding="utf-8",
            )
        else:
            if desktop_file.exists():
                desktop_file.unlink()
        self.env_info = check_kwin_environment()
        self.bridge.stateChanged.emit()
        return self.env_info["autostart_enabled"]

    # -- AI Tiers ----------------------------------------------------------

    def _apply_tier_values(self, tier: TierEvaluation) -> None:
        ai_cfg = dict(self.config["ai_companion"])
        ai_cfg["enabled"] = tier.tier_id != "none"
        ai_cfg["ai_tier"] = tier.tier_id
        ai_cfg["hybrid_gpu_layers"] = tier.gpu_layers
        ai_cfg["hybrid_cpu_threads"] = tier.cpu_threads
        if not tier.supports_cloud_offload:
            ai_cfg["cloud_offload_enabled"] = False
        self.config["ai_companion"] = ai_cfg
        en = dict(self.config.get("enabled_widgets", {}))
        en["07_ai_assistant"] = tier.tier_id != "none"
        self.config["enabled_widgets"] = en
        self.config = validate_and_normalize_config(self.config)

    def set_ai_features_enabled(self, enabled: bool) -> None:
        if not enabled:
            self.select_ai_tier("none")
            return
        if is_ai_features_enabled(self.config):
            return
        candidates = [t for t in self.ai_tiers if t.tier_id != "none" and t.available]
        chosen = next((t for t in candidates if t.recommended), None)
        if chosen is None and candidates:
            chosen = candidates[0]
        if chosen is None:
            self.status_banner = "No AI tier is supported on this hardware."
            self.bridge.stateChanged.emit()
            return
        self.select_ai_tier(chosen.tier_id)

    def select_ai_tier(self, tier_id: str) -> bool:
        tier = next((t for t in self.ai_tiers if t.tier_id == str(tier_id).strip().lower()), None)
        if tier is None or not tier.available:
            if tier is not None and not tier.available:
                self.status_banner = f"Locked: {tier.lock_reason}"
                self.bridge.stateChanged.emit()
            return False
        self._apply_tier_values(tier)
        self.status_banner = f"AI profile set to {tier.name}"
        self.bridge.stateChanged.emit()
        return True

    def set_cloud_offload(self, enabled: bool) -> None:
        self.config["ai_companion"]["cloud_offload_enabled"] = bool(enabled)
        self.config = validate_and_normalize_config(self.config)
        self.bridge.stateChanged.emit()

    def set_agy_cli_template(self, tmpl: str) -> None:
        clean = str(tmpl or "").strip()
        if clean:
            self.config["ai_companion"]["agy_cli_template"] = clean
            self.config = validate_and_normalize_config(self.config)
            self.agy_status.update(check_agy_cli(clean))
            self.bridge.stateChanged.emit()

    async def run_agy_test(self) -> dict[str, Any]:
        self.agy_status["testing"] = True
        self.agy_status["test_message"] = "Testing cloud CLI handshake..."
        self.bridge.stateChanged.emit()
        tmpl = str(self.config["ai_companion"].get("agy_cli_template", "agy -p {prompt}"))
        res = await test_agy_connection(tmpl)
        self.agy_status.update(check_agy_cli(tmpl))
        self.agy_status["testing"] = False
        self.agy_status["test_ok"] = bool(res.get("ok"))
        self.agy_status["test_message"] = str(res.get("message") or "")
        self.bridge.stateChanged.emit()
        return res

    def open_agy_terminal(self) -> None:
        term = shutil.which("konsole") or shutil.which("alacritty") or shutil.which("kitty")
        if not term:
            self.status_banner = "Open a terminal and run: agy --help"
            self.bridge.stateChanged.emit()
            return
        guide_cmd = (
            "echo '=== Shapeless Cloud Offload (agy CLI) Setup ==='; "
            "which agy && agy --version || echo 'Install agy CLI and sign in, then click Test Connection in Shapeless Setup.'; "
            "exec $SHELL"
        )
        try:
            if Path(term).name == "konsole":
                subprocess.Popen([term, "-e", "bash", "-lc", guide_cmd])
            else:
                subprocess.Popen([term, "-e", "bash", "-lc", guide_cmd])
        except Exception as exc:
            logger.debug("Could not launch terminal: %s", exc)

    # -- Appearance --------------------------------------------------------

    def set_appearance_param(self, key: str, value: Any) -> None:
        app_cfg = copy.deepcopy(self.config["appearance"])
        if key not in app_cfg:
            return
        default_presets = build_default_style_presets()
        presets = copy.deepcopy(app_cfg.get("style_presets") or default_presets)
        cur_style = str(app_cfg.get("ui_style", "tactile_soft")).strip().lower()
        if cur_style not in UI_STYLE_IDS:
            cur_style = "glassy"

        if key == "ui_style":
            target = str(value or "glassy").strip().lower()
            if target not in UI_STYLE_IDS or target == cur_style:
                return
            saved_cur = dict(presets.get(cur_style, default_presets[cur_style]))
            for pk in STYLE_PRESET_KEYS:
                if pk in app_cfg:
                    saved_cur[pk] = app_cfg[pk]
            presets[cur_style] = saved_cur
            target_p = dict(default_presets[target])
            if isinstance(presets.get(target), dict):
                target_p.update(presets[target])
            app_cfg["ui_style"] = target
            for pk in STYLE_PRESET_KEYS:
                app_cfg[pk] = target_p[pk]
            app_cfg["style_presets"] = presets
        else:
            app_cfg[key] = value
            if key == "wallpaper_radius_px":
                w_rad = max(0, min(40, int(round(float(value)))))
                app_cfg["compact_radius_px"] = min(30, max(0, int(round(w_rad * 0.6))))
            if key in STYLE_PRESET_KEYS:
                cur_p = dict(presets.get(cur_style, default_presets[cur_style]))
                cur_p[key] = value
                if key == "wallpaper_radius_px":
                    cur_p["compact_radius_px"] = app_cfg["compact_radius_px"]
                presets[cur_style] = cur_p
                app_cfg["style_presets"] = presets

        self.config["appearance"] = app_cfg
        self.config = validate_and_normalize_config(self.config)
        self.bridge.stateChanged.emit()
        self.bridge.appearancePreviewChanged.emit(dict(self.config["appearance"]))

    # -- Widgets & Layouts -------------------------------------------------

    def build_widget_entries(self) -> list[dict[str, Any]]:
        en = self.config.get("enabled_widgets", {})
        anc = self.config.get("widget_anchors", {})
        installed_ext = {p.manifest.widget_id: p for p in self.pkg_mgr.list_installed()}
        entries: list[dict[str, Any]] = []
        all_ids = list(dict.fromkeys([*WIDGET_METADATA.keys(), *installed_ext.keys()]))
        for wid in all_ids:
            if wid == "09_settings_hub":
                continue
            ext_pkg = installed_ext.get(wid)
            meta = WIDGET_METADATA.get(wid, {})
            opt_meta = OPTIONAL_OFFICIAL_WIDGETS.get(wid, {})
            zone = str(anc.get(wid, opt_meta.get("default_anchor", "top_left")))
            entries.append(
                {
                    "id": wid,
                    "name": ext_pkg.manifest.name if ext_pkg else str(meta.get("name", wid)),
                    "description": ext_pkg.manifest.description if ext_pkg else str(meta.get("description", "")),
                    "icon": str(meta.get("icon", "sparkle")),
                    "enabled": bool(en.get(wid, True)),
                    "anchor": zone,
                    "anchor_label": ANCHOR_ZONE_LABELS.get(zone, zone),
                    "is_core": wid in CORE_WIDGET_IDS,
                    "is_external": ext_pkg is not None,
                    "package_id": ext_pkg.manifest.package_id if ext_pkg else str(opt_meta.get("package_id", "")),
                }
            )
        return entries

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
        self.status_banner = f"Applied layout preset: {preset['name']}"
        self.bridge.stateChanged.emit()

    def set_widget_enabled(self, widget_id: str, enabled: bool) -> None:
        wid = str(widget_id)
        if wid == "07_ai_assistant" and enabled and not is_ai_features_enabled(self.config):
            self.set_ai_features_enabled(True)
            if not is_ai_features_enabled(self.config):
                return
        en = dict(self.config.get("enabled_widgets", {}))
        en[wid] = bool(enabled)
        self.config["enabled_widgets"] = en
        self.config["layout_preset"] = "custom"
        self.config = validate_and_normalize_config(self.config)
        self.bridge.stateChanged.emit()

    def set_widget_anchor(self, widget_id: str, zone: str) -> None:
        z = str(zone or "").strip().lower()
        if z not in ANCHOR_ZONE_ORDER:
            return
        anc = dict(self.config.get("widget_anchors", {}))
        anc[str(widget_id)] = z
        self.config["widget_anchors"] = anc
        self.config["layout_preset"] = "custom"
        self.config = validate_and_normalize_config(self.config)
        self.bridge.stateChanged.emit()

    def toggle_zone_grouped(self, zone: str) -> None:
        z = str(zone or "").strip().lower()
        if z not in ANCHOR_ZONE_ORDER:
            return
        key = spot_key("", z)
        zg = dict(self.config.get("zone_groups", {}))
        zg[key] = not bool(zg.get(key, True))
        self.config["zone_groups"] = zg
        self.config = validate_and_normalize_config(self.config)
        self.bridge.stateChanged.emit()

    # -- Hotspots & Shortcuts ----------------------------------------------

    def set_spatial_rule(self, key: str, value: Any) -> None:
        if key not in self.config["spatial_rules"]:
            return
        self.config["spatial_rules"][key] = value
        self.config = validate_and_normalize_config(self.config)
        self.bridge.stateChanged.emit()

    def build_keybind_entries(self) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        for aid, seq in sorted(self.config.get("keybinds", {}).items()):
            out.append({"id": str(aid), "label": str(aid).replace("_", " ").title(), "shortcut": str(seq)})
        return out

    # -- Dynamic Sheet 6 API Cards -----------------------------------------

    def build_active_api_cards(self) -> list[dict[str, Any]]:
        en = self.config.get("enabled_widgets", {})
        cards: list[dict[str, Any]] = []
        installed_ext = {p.manifest.widget_id: p for p in self.pkg_mgr.list_installed()}

        # Built-in optional widgets with API requirements
        for wid, meta in OPTIONAL_OFFICIAL_WIDGETS.items():
            if not en.get(wid, False):
                continue
            schema = meta.get("api_setup_schema") or []
            if not schema:
                continue
            cards.append(
                {
                    "widget_id": wid,
                    "title": meta["name"],
                    "subtitle": meta["description"],
                    "icon": meta.get("icon_name", "sparkle"),
                    "fields": [dict(f) for f in schema],
                }
            )

        # Mailbox card if enabled
        if en.get("08_mailbox_notifications", True):
            cards.append(
                {
                    "widget_id": "08_mailbox_notifications",
                    "title": "Mailbox & Alerts",
                    "subtitle": "Works automatically with the Chromium extension (Sheet 1), or configure optional IMAP.",
                    "icon": "mail",
                    "fields": [
                        {
                            "key": "email",
                            "label": "IMAP Email (Optional)",
                            "type": "text",
                            "secret": True,
                            "required": False,
                            "placeholder": "Leave blank if using the Browser Extension",
                        }
                    ],
                }
            )

        # External third-party widgets declaring api_setup_schema
        for wid, pkg in installed_ext.items():
            if wid in OPTIONAL_OFFICIAL_WIDGETS or not en.get(wid, True):
                continue
            if not pkg.manifest.api_setup_schema:
                continue
            cards.append(
                {
                    "widget_id": wid,
                    "title": pkg.manifest.name,
                    "subtitle": pkg.manifest.description,
                    "icon": "sparkle",
                    "fields": [dict(f) for f in pkg.manifest.api_setup_schema],
                }
            )
        return cards

    async def save_api_field(
        self, widget_id: str, field_key: str, value: str, is_secret: bool
    ) -> dict[str, Any]:
        clean_val = str(value or "").strip()
        if not clean_val:
            return {"ok": False}
        if is_secret and self.daemon is not None:
            ns = widget_id
            if widget_id == "03_osu_profile":
                ns = "osu"
            elif widget_id == "02_anime_planning":
                ns = "mal"
            elif widget_id == "04_steam_releases":
                ns = "steam"
            elif widget_id == "08_mailbox_notifications":
                ns = "mailbox:primary"
            await self.daemon.secrets_vault.set_secret(ns, field_key, clean_val)
        else:
            sec_key = (
                "osu"
                if widget_id == "03_osu_profile"
                else ("steam" if widget_id == "04_steam_releases" else widget_id)
            )
            cur = dict(self.config.get(sec_key) or {}) if isinstance(self.config.get(sec_key), dict) else {}
            cur[field_key] = clean_val
            self.config[sec_key] = cur
        self.status_banner = f"Saved {field_key} for {widget_id}"
        self.bridge.stateChanged.emit()
        return {"ok": True}

    def finish_setup(self, *, completed: bool = True) -> dict[str, Any]:
        self.config["setup_completed"] = True
        saved = self.store.save_sync(self.config)
        self.config = saved
        if self._on_finish is not None:
            try:
                self._on_finish(saved)
            except Exception:
                logger.exception("SetupWizard on_finish callback failed")
        self.bridge.setupFinished.emit(bool(completed))
        return saved

