"""Integration tests for distribution portability, Setup Wizard, Hardware/AI Tiers,
Two-Tier Custom Themes, and Modular External Widget Packages (.shapeless-widget)."""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


@pytest.fixture(scope="module")
def qt_app() -> Any:
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])
    return app


def test_hardware_profiler_ai_tier_gating_and_smart_hybrid_ratio() -> None:
    from core.system.hardware_profiler import (
        HardwareProfile,
        check_agy_cli,
        compute_smart_hybrid_ratio,
        evaluate_ai_tiers,
    )

    # 1. Low-VRAM laptop (8 GB RAM, 0 GB VRAM): only None & Light unlocked; Medium & Strong LOCKED
    low_hw = HardwareProfile(
        cpu_model="Test CPU",
        cpu_cores=4,
        cpu_threads=8,
        has_avx2=True,
        ram_total_gb=8.0,
        ram_available_gb=5.5,
        gpu_name="Integrated",
        gpu_vendor="none",
        vram_total_gb=0.0,
        vram_free_gb=0.0,
        disk_free_gb=40.0,
    )
    low_tiers = {t.tier_id: t for t in evaluate_ai_tiers(low_hw)}
    assert low_tiers["none"].available is True
    assert low_tiers["light"].available is True
    assert low_tiers["light"].recommended is True
    assert low_tiers["medium_gpu"].available is False
    assert "VRAM" in low_tiers["medium_gpu"].lock_reason
    assert low_tiers["strong_hybrid"].available is False
    assert "16 GB RAM" in low_tiers["strong_hybrid"].lock_reason

    # 2. High-spec hybrid workstation (32 GB RAM, 8 GB VRAM, 12 cores): all unlocked, smart ratio computed
    high_hw = HardwareProfile(
        cpu_model="Ryzen 9",
        cpu_cores=12,
        cpu_threads=24,
        has_avx2=True,
        ram_total_gb=32.0,
        ram_available_gb=24.0,
        gpu_name="RTX 4070",
        gpu_vendor="nvidia",
        vram_total_gb=8.0,
        vram_free_gb=7.2,
        disk_free_gb=120.0,
    )
    high_tiers = {t.tier_id: t for t in evaluate_ai_tiers(high_hw)}
    assert all(t.available for t in high_tiers.values())
    assert high_tiers["strong_hybrid"].recommended is True
    assert high_tiers["strong_hybrid"].gpu_share_pct + high_tiers["strong_hybrid"].cpu_share_pct == 100
    assert high_tiers["strong_hybrid"].gpu_layers > 0
    assert high_tiers["strong_hybrid"].cpu_threads >= 2

    # Smart hybrid ratio leaves >= 1.5 GB VRAM headroom on 4 GB GPU
    ratio_4gb = compute_smart_hybrid_ratio(4.0, 16.0, 8)
    assert 0 < ratio_4gb["gpu_share_pct"] < 100
    assert ratio_4gb["gpu_share_pct"] + ratio_4gb["cpu_share_pct"] == 100

    # Missing CLI binary handled gracefully
    agy_missing = check_agy_cli("nonexistent_agy_binary_xyz -p {prompt}")
    assert agy_missing["installed"] is False


def test_setup_wizard_six_sheets_qml_and_dynamic_apis(qt_app: Any, tmp_path: Path) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    from core.daemon.daemon import CoreDaemon
    from core.paths import AppPaths
    from core.system.hardware_profiler import HardwareProfile
    from core.ui.LayerShellWindow import AppPathsContext, WallpaperProvider
    from widgets.w00_setup_wizard.service import SetupWizardService

    low_hw = HardwareProfile(
        cpu_model="VM CPU",
        cpu_cores=4,
        cpu_threads=4,
        has_avx2=True,
        ram_total_gb=8.0,
        ram_available_gb=6.0,
        gpu_name="VirGL",
        gpu_vendor="none",
        vram_total_gb=0.0,
        vram_free_gb=0.0,
        disk_free_gb=25.0,
    )
    daemon = CoreDaemon(config_path=tmp_path / "config.json")
    wiz = SetupWizardService(
        daemon=daemon,
        config_path=tmp_path / "config.json",
        hardware_override=low_hw,
        packages_root=tmp_path / "pkgs",
        themes_root=tmp_path / "themes",
    )

    # Hardware-locked tier must be rejected
    assert wiz.select_ai_tier("strong_hybrid") is False
    assert wiz.select_ai_tier("medium_gpu") is False
    assert wiz.select_ai_tier("light") is True
    assert wiz.bridge.selectedAiTier == "light"

    # Quick square corners auto-square inner panels
    wiz.bridge.applyQuickCorner(0)
    assert wiz.bridge.wallpaperRadiusPx == 0
    assert wiz.bridge.effectiveInnerRadiusScale == 0.0

    # Layout presets: Minimal hides osu! API card; Dev restores osu! API card & author layout
    wiz.apply_layout_preset("minimal")
    api_ids_min = {c["widget_id"] for c in wiz.bridge.activeApiCards}
    assert "03_osu_profile" not in api_ids_min
    assert wiz.bridge.layoutPreset == "minimal"

    wiz.apply_layout_preset("dev")
    api_ids_dev = {c["widget_id"] for c in wiz.bridge.activeApiCards}
    assert "03_osu_profile" in api_ids_dev
    assert wiz.config["widget_anchors"]["01_clock_pomodoro"] == "top_center"
    assert wiz.config["widget_anchors"]["05_market_portfolio"] == "top_right"

    # Finish persists setup_completed = True
    saved = wiz.finish_setup(completed=True)
    assert saved["setup_completed"] is True
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))["setup_completed"] is True

    # SetupWizard.qml compiles cleanly with zero errors
    engine = QQmlEngine()
    engine.addImportPath(str(AppPaths.UI_DIR))
    engine.addImageProvider("wallpaper", WallpaperProvider())
    ctx = engine.rootContext()
    ctx.setContextProperty("AppPaths", AppPathsContext())
    ctx.setContextProperty("ThemeTokens", daemon.theme_tokens)
    ctx.setContextProperty("SetupService", wiz.bridge)
    comp = QQmlComponent(
        engine,
        QUrl.fromLocalFile(str(AppPaths.SRC_DIR / "widgets" / "w00_setup_wizard" / "SetupWizard.qml")),
    )
    assert [e.toString() for e in comp.errors()] == []
    obj = comp.create()
    assert obj is not None
    obj.deleteLater()


def test_two_tier_custom_theme_registry_and_code_trust_gate(tmp_path: Path) -> None:
    from core.themes.registry import ThemeRegistry

    reg = ThemeRegistry(themes_root=tmp_path / "themes")

    # Tier A: Resource theme save -> export -> delete -> import
    saved = reg.save_resource_theme(
        theme_id="terminal_noir",
        name="Terminal Noir",
        base_style="obsidian_flat",
        tokens={"wallpaper_radius_px": 0, "inner_radius_scale": 0.0, "surface_color_hex": "#0c0e14"},
        description="Sharp 0px terminal aesthetic",
    )
    assert saved.manifest.kind == "resource"
    assert saved.manifest.trusted is True

    archive = reg.export_theme("terminal_noir", tmp_path / "exports")
    assert archive.is_file() and archive.name.endswith(".shapeless-theme")
    assert reg.delete_theme("terminal_noir") is True
    assert reg.get_theme("terminal_noir") is None

    reimported = reg.import_theme(archive)
    assert reimported.manifest.theme_id == "terminal_noir"
    assert reimported.manifest.tokens["wallpaper_radius_px"] == 0

    # Tier B: Code theme scaffold -> pack -> untrusted blocks chrome -> trusted enables chrome URL
    code_src = reg.scaffold_code_theme(
        tmp_path / "src_arcane",
        "arcane_gold",
        "Arcane Gold",
        base_style="glassy",
    )
    pack_zip = tmp_path / "arcane_gold.shapeless-theme-pack"
    with zipfile.ZipFile(pack_zip, "w") as zf:
        for f in sorted(code_src.rglob("*")):
            if f.is_file():
                zf.write(f, arcname=f.relative_to(code_src).as_posix())

    imp_untrusted = reg.import_theme(pack_zip, trust_code=False)
    assert imp_untrusted.manifest.kind == "code"
    assert imp_untrusted.manifest.trusted is False
    assert imp_untrusted.runtime_overrides()["custom_panel_chrome_url"] == ""

    imp_trusted = reg.set_code_theme_trusted("arcane_gold", True)
    assert imp_trusted is not None
    assert imp_trusted.runtime_overrides()["custom_panel_chrome_url"].startswith("file://")


def test_external_widget_package_lifecycle_and_official_osu_pack(
    qt_app: Any, tmp_path: Path
) -> None:
    from core.daemon.daemon import CoreDaemon
    from core.packages.cli import main as cli_main
    from core.packages.widget_manager import WidgetPackageManager

    wm = WidgetPackageManager(packages_root=tmp_path / "installed_widgets")

    # 1. Scaffold pure-QML external widget -> pack -> install -> CoreDaemon discovers it!
    src_dir = wm.scaffold_widget(
        tmp_path / "my_hello",
        "hello-notes",
        "Hello Notes",
        pure_qml=True,
        anchor="bottom_right",
    )
    archive = wm.pack_directory(src_dir, tmp_path / "dist")
    assert archive.is_file() and archive.name.endswith(".shapeless-widget")

    installed = wm.install_from_archive(archive, validate_qml_compile=True)
    assert installed.manifest.package_id == "hello-notes"
    assert installed.manifest.widget_id == "ext_hello_notes"

    daemon = CoreDaemon(config_path=tmp_path / "config.json")
    discovered = daemon.discover_plugins(external_packages_dir=tmp_path / "installed_widgets")
    assert "ext_hello_notes" in daemon.plugins
    assert any(p.widget_id == "ext_hello_notes" for p in discovered)

    assert wm.uninstall("hello-notes") is True
    assert wm.list_installed() == []

    # 2. Pack official osu! optional widget into standalone `.shapeless-widget`
    osu_archive = wm.pack_official_optional_widget("03_osu_profile", tmp_path / "official")
    assert osu_archive.is_file()
    with zipfile.ZipFile(osu_archive, "r") as zf:
        mf = json.loads(zf.read("widget.json").decode("utf-8"))
        assert mf["package_id"] == "shapeless-widget-osu"
        assert mf["widget_id"] == "03_osu_profile"
        assert len(mf["api_setup_schema"]) >= 2

    # 3. CLI hardware-check runs cleanly
    assert cli_main(["hardware-check"]) == 0

