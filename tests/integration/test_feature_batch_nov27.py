"""Integration tests for Nov 27 feature batch:
1. 4 generic style presets (excluding unique fantasy/sci-fi) + per-preset config persistence
2. Edge blur & soft neuromorphic edges across KWin shader, fallback shader, and GlassSurface QML
3. Unified GlassSurface loading across all widget QMLs (zero errors, pure ASCII)
4. Financial Market Confluence Setup Radar + Native Trade Journal (paper-forex-journal-v1 compat)
5. Modular 9-zone Widget Anchor Map (stack & swap drop modes + live LayerShellWindow/EdgeHotspotWindow)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Property, QObject, QUrl, Signal
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from core.daemon.daemon import CoreDaemon
from core.paths import AppPaths
from core.ui.EdgeHotspotWindow import _DESKTOP_AREA_SPECS, _EDGE_STRIP_SPECS
from core.ui.LayerShellWindow import LayerShellWindow
from widgets.w05_market_pepperstone.service import MarketWidgetService
from widgets.w05_market_pepperstone.setup_radar import analyze_candles
from widgets.w05_market_pepperstone.trade_journal import TradeJournalStore
from widgets.w09_settings_hub.config_store import (
    ANCHOR_ZONE_ORDER,
    UI_STYLE_IDS,
    UI_STYLE_METADATA,
)
from widgets.w09_settings_hub.service import SettingsHubService


@pytest.fixture(scope="module")
def qt_app() -> QGuiApplication:
    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])
    return app


def test_four_generic_styles_and_per_preset_persistence(tmp_path: Path, qt_app: QGuiApplication) -> None:
    assert UI_STYLE_IDS == ("glassy", "matte_frost", "obsidian_flat", "tactile_soft")
    assert len(UI_STYLE_METADATA) == 4
    # Ensure unique styles are excluded as requested
    for sid in UI_STYLE_IDS:
        assert "fantasy" not in sid and "arcane" not in sid and "sci" not in sid and "orbital" not in sid

    daemon = CoreDaemon()
    svc = SettingsHubService("09_settings_hub", daemon, config_path=tmp_path / "config.json", enable_tray=False)

    # Fresh installs default to Tactile Soft (most readable without KWin glass plugin)
    assert svc.bridge.uiStyle == "tactile_soft"

    # Switch to Glassy and tune edge_blur + soft neuromorphic edges + panel tone + shadow strength + custom radius
    svc.update_appearance_param("ui_style", "glassy")
    svc.update_appearance_param("edge_blur", 0.42)
    svc.update_appearance_param("neuro_edge_enabled", True)
    svc.update_appearance_param("neuro_edge_intensity", 0.78)
    svc.update_appearance_param("neuro_panel_tone", -0.28)
    svc.update_appearance_param("neuro_shadow_strength", 1.55)
    svc.update_appearance_param("wallpaper_radius_px", 32)
    assert svc.bridge.uiStyle == "glassy"
    assert pytest.approx(svc.bridge.edgeBlur, abs=1e-3) == 0.42
    assert svc.bridge.neuroEdgeEnabled is True
    assert pytest.approx(svc.bridge.neuroEdgeIntensity, abs=1e-3) == 0.78
    assert pytest.approx(svc.bridge.neuroPanelTone, abs=1e-3) == -0.28
    assert pytest.approx(svc.bridge.neuroShadowStrength, abs=1e-3) == 1.55
    assert svc.bridge.wallpaperRadiusPx == 32

    # Switch to Matte Frost -> should load Matte Frost defaults, NOT Glassy's 32px radius
    svc.update_appearance_param("ui_style", "matte_frost")
    assert svc.bridge.uiStyle == "matte_frost"
    assert svc.bridge.wallpaperRadiusPx == 20
    assert svc.bridge.neuroEdgeEnabled is False
    assert pytest.approx(svc.bridge.neuroPanelTone, abs=1e-3) == 0.0
    assert pytest.approx(svc.bridge.neuroShadowStrength, abs=1e-3) == 1.0

    # Tune Matte Frost surface color & grain
    svc.update_appearance_param("surface_color_hex", "#1e2433")
    svc.update_appearance_param("grain_strength", 0.08)
    svc.update_appearance_param("wallpaper_radius_px", 16)

    # Switch to Obsidian Flat & Tactile Soft
    svc.update_appearance_param("ui_style", "obsidian_flat")
    assert svc.bridge.uiStyle == "obsidian_flat"
    assert svc.bridge.bgBlur == 0.0
    assert svc.bridge.surfaceColorHex == "#0d1017"

    svc.update_appearance_param("ui_style", "tactile_soft")
    assert svc.bridge.uiStyle == "tactile_soft"
    assert svc.bridge.neuroEdgeEnabled is True
    assert svc.bridge.surfaceColorHex == "#2b2e35"
    assert pytest.approx(svc.bridge.neuroEdgeIntensity, abs=1e-2) == 0.72
    svc.update_appearance_param("neuro_panel_tone", 0.99)  # clamps to +0.50
    svc.update_appearance_param("neuro_shadow_strength", 5.0)  # clamps to 2.00
    assert pytest.approx(svc.bridge.neuroPanelTone, abs=1e-3) == 0.50
    assert pytest.approx(svc.bridge.neuroShadowStrength, abs=1e-3) == 2.00

    # Reset ONLY Tactile Soft defaults -> must NOT wipe Glassy or Matte Frost saved tuning!
    svc.update_appearance_param("wallpaper_radius_px", 36)
    svc.reset_appearance_defaults()
    assert svc.bridge.uiStyle == "tactile_soft"
    assert svc.bridge.wallpaperRadiusPx == 24
    assert pytest.approx(svc.bridge.neuroPanelTone, abs=1e-3) == 0.0
    assert pytest.approx(svc.bridge.neuroShadowStrength, abs=1e-3) == 1.0

    # Switch back to Glassy -> every Glassy parameter is restored intact!
    svc.update_appearance_param("ui_style", "glassy")
    assert svc.bridge.uiStyle == "glassy"
    assert pytest.approx(svc.bridge.edgeBlur, abs=1e-3) == 0.42
    assert svc.bridge.neuroEdgeEnabled is True
    assert pytest.approx(svc.bridge.neuroEdgeIntensity, abs=1e-3) == 0.78
    assert pytest.approx(svc.bridge.neuroPanelTone, abs=1e-3) == -0.28
    assert pytest.approx(svc.bridge.neuroShadowStrength, abs=1e-3) == 1.55
    assert svc.bridge.wallpaperRadiusPx == 32

    # Switch back to Matte Frost -> Matte Frost saved tuning restored intact!
    svc.update_appearance_param("ui_style", "matte_frost")
    assert svc.bridge.surfaceColorHex == "#1e2433"
    assert pytest.approx(svc.bridge.grainStrength, abs=1e-3) == 0.08
    assert svc.bridge.wallpaperRadiusPx == 16

    # Square corners (0px) supported cleanly across both expanded & compact radii
    svc.update_appearance_param("wallpaper_radius_px", 0)
    assert svc.bridge.wallpaperRadiusPx == 0
    assert svc.bridge.compactRadiusPx == 0
    svc.update_appearance_param("wallpaper_radius_px", -10)
    assert svc.bridge.wallpaperRadiusPx == 0
    assert svc.bridge.compactRadiusPx == 0


class _MockStyleHost(QObject):
    appearanceChanged = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._style = "glassy"
        self._neuro = 0.0
        self._panel_tone = 0.0
        self._shadow_strength = 1.0
        self._surface = QColor("#141c28")
        self._opacity = 0.22

    @Property(str, notify=appearanceChanged)
    def uiStyle(self) -> str:  # noqa: N802
        return self._style

    @Property(float, notify=appearanceChanged)
    def effectiveNeuroIntensity(self) -> float:  # noqa: N802
        return self._neuro

    @Property(float, notify=appearanceChanged)
    def neuroPanelTone(self) -> float:  # noqa: N802
        return self._panel_tone

    @Property(float, notify=appearanceChanged)
    def neuroShadowStrength(self) -> float:  # noqa: N802
        return self._shadow_strength

    @Property(QColor, notify=appearanceChanged)
    def surfaceColor(self) -> QColor:  # noqa: N802
        return self._surface

    @Property(float, notify=appearanceChanged)
    def surfaceOpacity(self) -> float:  # noqa: N802
        return self._opacity

    def set_style(
        self,
        style: str,
        neuro: float,
        panel_tone: float = 0.0,
        shadow_strength: float = 1.0,
    ) -> None:
        self._style = style
        self._neuro = neuro
        self._panel_tone = panel_tone
        self._shadow_strength = shadow_strength
        self.appearanceChanged.emit()


def test_glass_surface_and_all_widget_qmls_compile_cleanly(qt_app: QGuiApplication) -> None:
    # 1. Verify GlassSurface reacts live to style & neuromorphic edge changes
    engine = QQmlEngine()
    host = _MockStyleHost()
    engine.rootContext().setContextProperty("WidgetHost", host)

    gs_comp = QQmlComponent(engine, QUrl.fromLocalFile(str(AppPaths.UI_DIR / "GlassSurface.qml")))
    assert gs_comp.status() == QQmlComponent.Status.Ready, gs_comp.errorString()
    gs = gs_comp.create()
    assert gs is not None
    assert gs.property("uiStyle") == "glassy"
    assert pytest.approx(float(gs.property("neuroAmount")), abs=1e-3) == 0.0

    host.set_style("glassy", 0.80, panel_tone=-0.35, shadow_strength=1.60)
    assert pytest.approx(float(gs.property("neuroAmount")), abs=1e-3) == 0.80
    assert pytest.approx(float(gs.property("hostNeuroPanelTone")), abs=1e-3) == -0.35
    assert pytest.approx(float(gs.property("hostNeuroShadowStrength")), abs=1e-3) == 1.60

    host.set_style("obsidian_flat", 0.80)
    assert pytest.approx(float(gs.property("neuroAmount")), abs=1e-3) == 0.0

    host.set_style("tactile_soft", 0.10, panel_tone=0.25, shadow_strength=1.40)
    assert float(gs.property("neuroAmount")) >= 0.45
    assert float(gs.property("computedBorderWidth")) == 0.0
    assert pytest.approx(float(gs.property("hostNeuroPanelTone")), abs=1e-3) == 0.25
    assert pytest.approx(float(gs.property("hostNeuroShadowStrength")), abs=1e-3) == 1.40

    # Verify analytic Gaussian SDF surface shader is compiled into .qsb
    surface_qsb = AppPaths.SHADERS_DIR / "glass_surface.frag.qsb"
    assert surface_qsb.is_file() and surface_qsb.stat().st_size > 1024, "Missing compiled glass_surface.frag.qsb"

    # 2. Verify ALL key widget QML files compile cleanly with zero syntax/binding errors
    qml_targets = [
        AppPaths.SRC_DIR / "core" / "ui" / "GlassSurface.qml",
        AppPaths.SRC_DIR / "core" / "ui" / "GlassTooltip.qml",
        AppPaths.SRC_DIR / "core" / "ui" / "RefractivePanel.qml",
        AppPaths.SRC_DIR / "core" / "ui" / "TopLeftSlotPager.qml",
        AppPaths.SRC_DIR / "ai_companion" / "ui" / "GlassChatBubble.qml",
        AppPaths.SRC_DIR / "ai_companion" / "ui" / "PNGTuberStage.qml",
        AppPaths.SRC_DIR / "ai_companion" / "ui" / "AiCompanionWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w01_clock_pomodoro" / "ClockWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w02_anime_planning" / "AnimeWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w03_osu_profile" / "OsuWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w04_steam_library" / "SteamWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w05_market_pepperstone" / "MarketWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicFullscreenView.qml",
        AppPaths.SRC_DIR / "widgets" / "w08_mailbox_notifications" / "MailboxWidget.qml",
        AppPaths.SRC_DIR / "widgets" / "w09_settings_hub" / "SettingsHub.qml",
    ]
    for path in qml_targets:
        text = path.read_text(encoding="utf-8")
        assert all(ord(c) <= 127 for c in text), f"Non-ASCII in {path}"
        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(path)))
        assert comp.status() == QQmlComponent.Status.Ready, f"QML error in {path}: {comp.errorString()}"


def _make_breakout_candles() -> list[dict[str, Any]]:
    """Construct a realistic range with repeated resistance at 105.0, then bullish breakout."""
    bars: list[dict[str, Any]] = []
    # 55 bars oscillating between ~100 and ~105 with clear rising EMA bias near the end
    pattern = [
        101.0, 102.2, 104.9, 103.5, 101.8, 100.2, 101.5, 103.0, 105.0, 103.8,
        102.0, 100.3, 101.4, 103.2, 104.95, 103.6, 102.1, 100.5, 101.8, 103.5,
        104.9, 103.9, 102.6, 101.2, 102.0, 103.1, 104.2, 104.85, 104.1, 103.2,
        103.6, 104.0, 104.3, 104.1, 104.4, 104.5, 104.3, 104.6, 104.5, 104.7,
        104.6, 104.8, 104.7, 104.85, 104.9,
    ]
    prev = 100.8
    for i, close in enumerate(pattern):
        op = prev
        hi = max(op, close) + 0.15
        lo = min(op, close) - 0.15
        bars.append({"open": op, "high": hi, "low": lo, "close": close, "timestamp": i * 3600})
        prev = close
    # Final conviction breakout candle closing decisively above 105.0 resistance
    bars.append({"open": 104.9, "high": 107.6, "low": 104.8, "close": 107.3, "timestamp": 999999})
    return bars


def _make_squeeze_candles() -> list[dict[str, Any]]:
    """Construct an initial volatile swing followed by tight BB-inside-KC compression."""
    bars: list[dict[str, Any]] = []
    # Volatile first 25 bars so ATR/Keltner is wider
    for i in range(25):
        base = 200.0 + (4.0 if i % 2 == 0 else -4.0)
        bars.append({"open": base - 1.5, "high": base + 3.5, "low": base - 3.5, "close": base + 1.5})
    # Tightly compressed 12 bars with tiny close variance inside Keltner bands
    for i in range(12):
        c = 200.0 + (0.08 if i % 2 == 0 else -0.08)
        bars.append({"open": 200.0, "high": 201.4, "low": 198.6, "close": c})
    return bars


def test_setup_radar_breakout_and_squeeze() -> None:
    bo = analyze_candles("XAUUSD", "1h", _make_breakout_candles())
    assert bo["has_data"] is True
    assert bo["setup_type"] == "BREAKOUT_LONG"
    assert bo["badge"] == "BO+"
    assert bo["direction"] == 1
    assert bo["score"] >= 4
    assert len(bo["checklist"]) == 5
    assert len(bo["sr_zones"]) >= 1
    assert bo["stop_loss"] < bo["entry"] < bo["target_2r"] < bo["target_3r"]

    sqz = analyze_candles("EURUSD", "4h", _make_squeeze_candles())
    assert sqz["has_data"] is True
    assert sqz["squeeze_active"] is True
    assert sqz["squeeze_bars"] >= 3


def test_trade_journal_analytics_and_html_json_import(tmp_path: Path, qt_app: QGuiApplication) -> None:
    store = TradeJournalStore(path=tmp_path / "journal.json")
    store.update_settings(start=10000.0, risk=1.0, currency="EUR")

    # Wrong-side stop must be rejected cleanly
    ok_bad, err_msg, _ = store.add_trade(
        {"pair": "EUR/USD", "dir": 1, "entry": 1.1000, "stop": 1.1050}
    )
    assert ok_bad is False
    assert "below" in err_msg.lower()

    # Log 2 closed trades (+2R rules followed, -1R rules broken) and 1 open trade
    ok1, _, t1 = store.add_trade(
        {
            "id": 1700000000001,
            "pair": "EUR/USD",
            "dir": 1,
            "entry": 1.1000,
            "stop": 1.0950,
            "target": 1.1100,
            "exit": 1.1100,
            "setup": "Breakout",
            "conf": 4,
            "mood": "Calm",
            "why": "Clean H1 breakout",
            "plan": True,
        }
    )
    ok2, _, t2 = store.add_trade(
        {
            "id": 1700000000002,
            "pair": "GBP/USD",
            "dir": -1,
            "entry": 1.2500,
            "stop": 1.2550,
            "exit": 1.2550,
            "setup": "Gut feeling",
            "conf": 2,
            "mood": "FOMO",
            "why": "Chased candle",
            "plan": False,
        }
    )
    ok3, _, t3 = store.add_trade(
        {
            "id": 1700000000003,
            "pair": "XAUUSD",
            "dir": 1,
            "entry": 2400.0,
            "stop": 2390.0,
            "target": 2420.0,
            "setup": "Breakout",
            "conf": 5,
            "mood": "Calm",
            "plan": True,
        }
    )
    assert ok1 and ok2 and ok3 and t1 and t2 and t3

    stats = store.compute_stats(live_quotes={"XAUUSD": {"bid": 2415.0, "ask": 2415.5}})
    assert stats["closed_count"] == 2
    assert stats["open_count"] == 1
    assert pytest.approx(stats["balance"], abs=0.01) == 10100.0  # +200 - 100
    assert pytest.approx(stats["expectancy_r"], abs=0.01) == 0.50
    assert pytest.approx(stats["rules_followed_avg_r"], abs=0.01) == 2.0
    assert pytest.approx(stats["rules_broken_avg_r"], abs=0.01) == -1.0
    assert pytest.approx(stats["unrealized_r"], abs=0.01) == 1.5
    assert len(stats["equity_curve"]) == 3
    assert any(s["name"] == "Breakout" and s["avg_r"] == 2.0 for s in stats["setup_breakdown"])
    assert any(m["name"] == "FOMO" and m["avg_r"] == -1.0 for m in stats["mood_breakdown"])

    # Export CSV & verify file
    csv_path = store.export_csv_file(target_dir=tmp_path)
    assert csv_path.is_file()
    assert "EUR/USD" in csv_path.read_text(encoding="utf-8")

    # Import paper-forex-journal-v1 HTML localStorage payload into a fresh store
    html_payload = json.dumps(
        {
            "start": 25000,
            "risk": 0.5,
            "trades": [
                {
                    "id": 1710000000000,
                    "pair": "USD/JPY",
                    "dir": 1,
                    "entry": 150.0,
                    "stop": 149.5,
                    "target": 151.0,
                    "exit": 151.0,
                    "setup": "Support / resistance bounce",
                    "conf": "4",
                    "mood": "Calm",
                    "why": "H4 demand touch",
                    "lesson": "Hold to target",
                    "plan": True,
                }
            ],
        }
    )
    store2 = TradeJournalStore(path=tmp_path / "imported.json")
    ok_imp, _msg, added = store2.import_json(html_payload)
    assert ok_imp is True
    assert added == 1
    st2 = store2.compute_stats()
    assert st2["starting_balance"] == 25000.0
    assert st2["one_r_amount"] == 125.0
    assert pytest.approx(st2["balance"], abs=0.01) == 25250.0

    # Verify MarketWidgetService bridges Radar -> 1-click Plan Trade cleanly
    daemon = CoreDaemon()
    msvc = MarketWidgetService(daemon, journal_path=tmp_path / "svc_journal.json")
    msvc.bridge.set_active_symbol_state("XAUUSD")
    msvc.bridge.apply_snapshot(
        symbols=[{"symbol": "XAUUSD", "bid": 107.3, "ask": 107.4, "change_pct": 2.1}],
        tick={"bid": 107.3, "ask": 107.4},
        candles=_make_breakout_candles(),
        positions=[],
        account={},
        mode="TRADINGVIEW",
    )
    assert msvc.bridge.activeSetup["badge"] == "BO+"
    assert msvc.bridge.symbols[0]["radar_badge"] == "BO+"
    msvc.bridge.planTradeFromSetup()
    assert msvc.bridge.journalDraft["pair"] == "XAUUSD"
    assert msvc.bridge.journalDraft["dir"] == 1


def test_nine_zone_anchor_stack_swap_and_hotspots(tmp_path: Path, qt_app: QGuiApplication) -> None:
    # Verify all 9 zones have EdgeHotspotWindow specs
    for z in ANCHOR_ZONE_ORDER:
        assert z in _EDGE_STRIP_SPECS
        assert z in _DESKTOP_AREA_SPECS

    daemon = CoreDaemon()
    svc = SettingsHubService("09_settings_hub", daemon, config_path=tmp_path / "anchors.json", enable_tray=False)

    # Default anchors
    assert svc.bridge.widgetAnchors["01_clock_pomodoro"] == "top_center"
    assert svc.bridge.widgetAnchors["05_market_portfolio"] == "top_right"
    assert svc.bridge.widgetAnchors["06_music_player"] == "bottom_left"

    # Stack mode: moving Clock to top_right stacks alongside Market
    svc.set_widget_anchor("01_clock_pomodoro", "top_right", drop_mode="stack")
    assert svc.bridge.widgetAnchors["01_clock_pomodoro"] == "top_right"
    assert svc.bridge.widgetAnchors["05_market_portfolio"] == "top_right"

    # Swap mode: moving Music (bottom_left) to top_right swaps both occupants to bottom_left
    svc.set_widget_anchor("06_music_player", "top_right", drop_mode="swap")
    assert svc.bridge.widgetAnchors["06_music_player"] == "top_right"
    assert svc.bridge.widgetAnchors["01_clock_pomodoro"] == "bottom_left"
    assert svc.bridge.widgetAnchors["05_market_portfolio"] == "bottom_left"

    # Moving to a previously empty zone like bottom_right works cleanly
    svc.set_widget_anchor("07_ai_assistant", "bottom_right", drop_mode="stack")
    assert svc.bridge.widgetAnchors["07_ai_assistant"] == "bottom_right"

    # Reset restores defaults
    svc.reset_widget_anchors()
    assert svc.bridge.widgetAnchors["01_clock_pomodoro"] == "top_center"
    assert svc.bridge.widgetAnchors["07_ai_assistant"] == "left_center"

    # Multi-screen placement + cross-screen swap + per-spot Group/Ungroup persistence
    svc.set_widget_placement("01_clock_pomodoro", "top_right", target_screen="DP-1", drop_mode="stack")
    svc.set_widget_placement("04_steam_releases", "top_right", target_screen="DP-1", drop_mode="stack")
    assert svc.bridge.widgetScreens["01_clock_pomodoro"] == "DP-1"
    assert svc.bridge.widgetScreens["04_steam_releases"] == "DP-1"
    assert svc.bridge.widgetAnchors["01_clock_pomodoro"] == "top_right"
    assert svc.bridge.widgetAnchors["04_steam_releases"] == "top_right"

    # Toggle DP-1:top_right to Ungrouped and back to Grouped
    svc.set_zone_grouped("DP-1", "top_right", False)
    assert svc.bridge.zoneGroups["DP-1:top_right"] is False
    svc.set_zone_grouped("DP-1", "top_right", True)
    assert svc.bridge.zoneGroups["DP-1:top_right"] is True

    # Cross-screen swap: swapping Market (Main:top_right) onto DP-1:top_right moves DP-1 occupants to Main:top_right
    svc.set_widget_placement("05_market_portfolio", "top_right", target_screen="DP-1", drop_mode="swap")
    assert svc.bridge.widgetScreens["05_market_portfolio"] == "DP-1"
    assert svc.bridge.widgetScreens["01_clock_pomodoro"] == ""
    assert svc.bridge.widgetAnchors["01_clock_pomodoro"] == "top_right"

    svc.reset_widget_anchors()
    assert svc.bridge.widgetScreens["05_market_portfolio"] == ""
    assert svc.bridge.zoneGroups.get(":top_left", True) is True

    # Verify LayerShellWindow supports live set_anchor, set_layout_offset, anchor-aware morph rects, & dynamic clusterSlots
    win = LayerShellWindow(
        widget_id="test_anchor_win",
        anchor="top_right",
        qml_entry=AppPaths.UI_DIR / "TopLeftSlotPager.qml",
        surface_size=(520, 260),
        rest_primary_size=(520, 260),
        theme_tokens=daemon.theme_tokens,
        shadow_pad=0,
    )
    win.set_cluster_slots(
        [
            {"widget_id": "05_market_portfolio", "display_name": "Market Portfolio", "active": True, "has_pulse": False, "urgent": False},
            {"widget_id": "01_clock_pomodoro", "display_name": "Clock & Pomodoro", "active": False, "has_pulse": False, "urgent": False},
        ],
        managed=True,
    )
    pager_root = win.rootObject()
    assert pager_root is not None
    assert bool(pager_root.property("visible")) is True
    assert float(pager_root.property("implicitWidth")) > 20.0

    # When solo or ungrouped (empty slots), pager pill collapses cleanly to invisible / 0 width
    win.set_cluster_slots([], managed=True)
    assert bool(pager_root.property("visible")) is False
    assert float(pager_root.property("implicitWidth")) == 0.0

    # Ungrouped layout offset shifts logical origin cleanly without overlap
    orig_top_right = win.logical_origin()
    win.set_layout_offset(460, 0)
    shifted_top_right = win.logical_origin()
    assert shifted_top_right.x() < orig_top_right.x()
    win.set_layout_offset(0, 0)

    # Anchor-aware global primary rect & surface clamping stay finite and in-bounds across all 9 zones
    for zone in ANCHOR_ZONE_ORDER:
        win.set_anchor(zone)
        assert win.anchor == zone
        gp = win.global_primary_rect()
        assert gp.width() == 520.0 and gp.height() == 260.0
        clamped = win.clamp_rect_to_surface(gp.translated(-win.logical_origin()))
        assert clamped.x() >= 0.0 and clamped.y() >= 0.0
    win.close()

    # Regression check: SettingsHub Tab 1 Screen Anchor Map must never collapse into top-right corner!
    sh_engine = QQmlEngine()
    sh_engine.addImportPath(str(AppPaths.UI_DIR))
    sh_ctx = sh_engine.rootContext()
    sh_ctx.setContextProperty("SettingsService", svc.bridge)
    sh_ctx.setContextProperty("ThemeTokens", daemon.theme_tokens)
    sh_comp = QQmlComponent(
        sh_engine,
        QUrl.fromLocalFile(str(AppPaths.SRC_DIR / "widgets" / "w09_settings_hub" / "SettingsHub.qml")),
    )
    assert sh_comp.status() == QQmlComponent.Status.Ready, sh_comp.errorString()
    sh_obj = sh_comp.create()
    assert sh_obj is not None
    sh_obj.setProperty("width", 980)
    sh_obj.setProperty("height", 680)
    sh_obj.setProperty("currentTab", 1)
    qt_app.processEvents()

    def _find_child(item: Any, obj_name_or_prop: str) -> Any:
        for ch in item.childItems():
            if ch.property("availW") is not None and ch.property("aspect") is not None:
                return ch
            found = _find_child(ch, obj_name_or_prop)
            if found is not None:
                return found
        return None

    mc = _find_child(sh_obj, "monitorCanvas")
    assert mc is not None, "Could not locate monitorCanvas inside SettingsHub Tab 1"
    assert float(mc.property("width")) >= 300.0, f"monitorCanvas collapsed to width={mc.property('width')}"
    assert float(mc.property("height")) >= 180.0, f"monitorCanvas collapsed to height={mc.property('height')}"
    sh_obj.deleteLater()

    # Verify anchor-aware W1 alignment & mitosis/expansion flip across Market, Music, and Clock
    market_win = LayerShellWindow(
        widget_id="05_market_portfolio",
        anchor="bottom_right",
        qml_entry=AppPaths.SRC_DIR / "widgets" / "w05_market_pepperstone" / "MarketWidget.qml",
        surface_size=(1356, 930),
        rest_primary_size=(480, 310),
        theme_tokens=daemon.theme_tokens,
        shadow_pad=0,
    )
    mroot = market_win.rootObject()
    assert mroot is not None
    # Pinned to bottom_right: passive 480x310 hugs bottom-right corner (x=876, y=620) & expands UP+LEFT!
    assert int(mroot.property("mainX")) == 1356 - 480
    assert int(mroot.property("mainY")) == 930 - 310
    assert int(mroot.property("w2X")) == (1356 - 480) - 16 - 380
    # Re-anchor live to top_left: hugs top-left (x=0, y=0) & opens W2 RIGHT!
    market_win.set_anchor("top_left")
    assert int(mroot.property("mainX")) == 0
    assert int(mroot.property("mainY")) == 0
    assert int(mroot.property("w2X")) == 480 + 16
    market_win.close()

    music_win = LayerShellWindow(
        widget_id="06_music_player",
        anchor="bottom_right",
        qml_entry=AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicWidget.qml",
        surface_size=(876, 240),
        rest_primary_size=(520, 240),
        theme_tokens=daemon.theme_tokens,
        shadow_pad=0,
    )
    muroot = music_win.rootObject()
    assert muroot is not None
    # Pinned to bottom_right: W1 (520px) sits flush on right edge (x=356), Lyrics W2 flips LEFT (x=0)!
    assert int(muroot.property("w1X")) == 356
    assert int(muroot.property("w2X")) == 0
    music_win.set_anchor("bottom_left")
    assert int(muroot.property("w1X")) == 0
    assert int(muroot.property("w2X")) == 536
    music_win.close()

    clock_win = LayerShellWindow(
        widget_id="01_clock_pomodoro",
        anchor="bottom_center",
        qml_entry=AppPaths.SRC_DIR / "widgets" / "w01_clock_pomodoro" / "ClockWidget.qml",
        surface_size=(520, 576),
        rest_primary_size=(520, 260),
        theme_tokens=daemon.theme_tokens,
        shadow_pad=0,
    )
    croot = clock_win.rootObject()
    assert croot is not None
    # Pinned to bottom_center: W1 (260px) sits flush on bottom edge (y=316) & W2 opens UPWARD!
    assert int(croot.property("w1Y")) == 316
    clock_win.set_anchor("top_center")
    assert int(croot.property("w1Y")) == 0
    clock_win.close()


def test_inner_panel_rounding_auto_manual_preset_persistence_and_glass_surface(
    qt_app: Any, tmp_path: Path
) -> None:
    """Auto inner rounding squares all inner panels at 0px outer radius and supports manual factor per preset."""
    from core.daemon.daemon import CoreDaemon
    from core.paths import AppPaths
    from core.ui.LayerShellWindow import LayerShellWindow
    from widgets.w09_settings_hub.config_store import (
        UI_STYLE_IDS,
        build_default_style_presets,
        compute_effective_inner_radius_scale,
    )
    from widgets.w09_settings_hub.service import SettingsHubService

    # 1. Defaults & math helper
    presets = build_default_style_presets()
    for sid in UI_STYLE_IDS:
        assert presets[sid]["inner_radius_scale"] == -1.0
    assert compute_effective_inner_radius_scale(25, -1.0) == 1.0
    assert compute_effective_inner_radius_scale(20, -1.0) == 1.0
    assert compute_effective_inner_radius_scale(14, -1.0) == 0.7
    assert compute_effective_inner_radius_scale(10, -1.0) == 0.5
    assert compute_effective_inner_radius_scale(0, -1.0) == 0.0
    assert compute_effective_inner_radius_scale(25, 0.0) == 0.0
    assert compute_effective_inner_radius_scale(0, 1.25) == 1.25
    assert compute_effective_inner_radius_scale(25, 9.0) == 1.5

    # 2. SettingsHubService Auto tracking + manual override + per-preset save/restore
    daemon = CoreDaemon()
    svc = SettingsHubService(
        "09_settings_hub", daemon, config_path=tmp_path / "config.json", enable_tray=False
    )

    assert svc.bridge.innerRadiusScale == -1.0
    assert svc.bridge.effectiveInnerRadiusScale == 1.0

    # Setting outer Corner Radius to 0px in Auto mode automatically squares inner panels (0.0)
    svc.update_appearance_param("wallpaper_radius_px", 0)
    assert svc.bridge.wallpaperRadiusPx == 0
    assert svc.bridge.innerRadiusScale == -1.0
    assert svc.bridge.effectiveInnerRadiusScale == 0.0

    # Manual override stays independent of outer Corner Radius and is saved per style preset
    svc.update_appearance_param("wallpaper_radius_px", 24)
    assert svc.bridge.effectiveInnerRadiusScale == 1.0
    svc.update_appearance_param("inner_radius_scale", 0.35)
    assert svc.bridge.innerRadiusScale == 0.35
    assert svc.bridge.effectiveInnerRadiusScale == 0.35

    # Switch to obsidian_flat (still Auto = -1.0 -> 14/20 = 0.7) then back to tactile_soft (restores 0.35)
    svc.update_appearance_param("ui_style", "obsidian_flat")
    assert svc.bridge.innerRadiusScale == -1.0
    assert svc.bridge.effectiveInnerRadiusScale == 0.7
    svc.update_appearance_param("ui_style", "tactile_soft")
    assert svc.bridge.innerRadiusScale == 0.35
    assert svc.bridge.effectiveInnerRadiusScale == 0.35

    # Reset back to Auto (-1.0)
    svc.update_appearance_param("inner_radius_scale", -1.0)
    assert svc.bridge.innerRadiusScale == -1.0
    assert svc.bridge.effectiveInnerRadiusScale == 1.0

    # 3. Live LayerShellWindow + GlassSurface propagation
    win = LayerShellWindow(
        widget_id="08_mailbox_notifications",
        anchor="top_left",
        qml_entry=AppPaths.SRC_DIR / "widgets" / "w08_mailbox_notifications" / "MailboxWidget.qml",
        surface_size=(916, 340),
        rest_primary_size=(540, 340),
        theme_tokens=daemon.theme_tokens,
        shadow_pad=0,
    )
    try:
        root_obj = win.rootObject()
        assert root_obj is not None

        def _find_glass_surface(item: Any) -> Any:
            for ch in item.childItems():
                if (
                    ch.property("effectiveRadius") is not None
                    and ch.property("sharpnessFactor") is not None
                    and float(ch.property("radius") or 0) >= 10.0
                ):
                    return ch
                found = _find_glass_surface(ch)
                if found is not None:
                    return found
            return None

        gs = _find_glass_surface(root_obj)
        assert gs is not None, "Could not locate GlassSurface inside MailboxWidget"
        base_r = float(gs.property("radius"))

        # Outer 0px + Auto -> GlassSurface goes sharp 0px with sharpnessFactor == 1.0
        win.applyAppearance({"wallpaper_radius_px": 0, "inner_radius_scale": -1.0})
        qt_app.processEvents()
        assert win.effectiveInnerRadiusScale == 0.0
        assert float(gs.property("effectiveRadius")) == 0.0
        assert float(gs.property("sharpnessFactor")) == 1.0

        # Manual 0.5 factor -> half radius even when outer is 0px
        win.applyAppearance({"wallpaper_radius_px": 0, "inner_radius_scale": 0.5})
        qt_app.processEvents()
        assert win.effectiveInnerRadiusScale == 0.5
        assert abs(float(gs.property("effectiveRadius")) - base_r * 0.5) < 0.01
        assert float(gs.property("sharpnessFactor")) == 0.0
    finally:
        win.close()


def test_mitosis_motion_strict_containment_monotonicity_and_resizing_mother(
    qt_app: Any,
) -> None:
    """Verify mitosis children emerge/absorb strictly inside primaryRect, move monotonically
    (zero close-bounce/pop), zero bridge bulge at rest/tuck, and stay tethered while mother resizes."""
    from PySide6.QtCore import QRectF, QUrl
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    from core.paths import AppPaths
    from core.ui.LayerShellWindow import AppPathsContext, WallpaperProvider

    engine = QQmlEngine()
    engine.addImportPath(str(AppPaths.UI_DIR))
    engine.addImageProvider("wallpaper", WallpaperProvider())
    ctx = engine.rootContext()
    ctx.setContextProperty("AppPaths", AppPathsContext())
    ctx.setContextProperty("WidgetId", "mitosis_test")

    comp = QQmlComponent(engine, QUrl.fromLocalFile(str(AppPaths.UI_DIR / "RefractivePanel.qml")))
    assert [e.toString() for e in comp.errors()] == []
    panel = comp.create()
    assert panel is not None

    try:
        panel.setProperty("width", 1356)
        panel.setProperty("height", 930)

        # Test all 4 split directions + oversized child (Market passive 480x310 with 380x420 child!)
        cases = [
            ("right", QRectF(0, 0, 620, 360), QRectF(636, 0, 360, 360)),
            ("left", QRectF(876, 0, 480, 310), QRectF(480, 0, 380, 420)),
            ("bottom", QRectF(0, 0, 520, 260), QRectF(0, 276, 520, 300)),
            ("top", QRectF(0, 316, 520, 260), QRectF(0, 0, 520, 300)),
        ]
        for side, p_rect, c_rect in cases:
            panel.setProperty("primaryRect", p_rect)
            spec = panel.captureChildSpec(c_rect, p_rect)
            spec_d = spec.toVariant() if hasattr(spec, "toVariant") else spec
            assert spec_d["side"] == side, f"Expected side={side}, got {spec_d}"

            # 1. At t = 0.005 (right before disappearing), child MUST be 100% strictly inside primaryRect!
            tiny = panel.animatedChildRect(QRectF(0, 0, 0, 0), spec, 0.005)
            assert tiny.x() >= p_rect.x() - 0.5, f"{side}: left protruded {tiny} vs {p_rect}"
            assert tiny.x() + tiny.width() <= p_rect.x() + p_rect.width() + 0.5, f"{side}: right protruded {tiny} vs {p_rect}"
            assert tiny.y() >= p_rect.y() - 0.5, f"{side}: top protruded {tiny} vs {p_rect}"
            assert tiny.y() + tiny.height() <= p_rect.y() + p_rect.height() + 0.5, f"{side}: bottom protruded {tiny} vs {p_rect}"

            # 2. Strictly monotonic sweep t = 1.0 -> 0.05 (never reverses direction mid-close!)
            prev_extent = None
            for step in range(20, 0, -1):
                t = step / 20.0
                r = panel.animatedChildRect(QRectF(0, 0, 0, 0), spec, t)
                if side == "right":
                    extent = r.x() + r.width() - (p_rect.x() + p_rect.width())
                elif side == "left":
                    extent = p_rect.x() - r.x()
                elif side == "bottom":
                    extent = r.y() + r.height() - (p_rect.y() + p_rect.height())
                else:
                    extent = p_rect.y() - r.y()
                if prev_extent is not None:
                    assert extent <= prev_extent + 1e-4, f"{side}: reversed outward at t={t}: {extent} > {prev_extent}"
                prev_extent = extent

            # 3. At t = 0.003, collapses cleanly to empty rect
            gone = panel.animatedChildRect(QRectF(0, 0, 0, 0), spec, 0.003)
            assert gone.width() == 0.0 and gone.height() == 0.0

        # 4. Liquid bridge k is strictly 0 when tucked (<=0.08) and at rest (1.0), peaking in gap (~0.5)
        assert float(panel.bridgeKForProgress(0.0)) == 0.0
        assert float(panel.bridgeKForProgress(0.08)) == 0.0
        assert float(panel.bridgeKForProgress(0.50)) > 15.0
        assert float(panel.bridgeKForProgress(1.0)) == 0.0

        # 5. Growing/shrinking mother (Market 960x930 -> 480x310 while closing left child):
        #    child MUST stay tethered to the live moving mother edge and tuck inside the shrunk mother!
        big_p = QRectF(396, 0, 960, 930)
        left_c = QRectF(0, 0, 380, 420)
        panel.setProperty("primaryRect", big_p)
        market_spec = panel.captureChildSpec(left_c, big_p)
        # Now mother shrinks to passive 480x310 at x=876 while child closes
        small_p = QRectF(876, 0, 480, 310)
        panel.setProperty("primaryRect", small_p)
        mid_r = panel.animatedChildRect(QRectF(0, 0, 0, 0), market_spec, 0.5)
        # Must be anchored near x=876, NOT stranded back at x=0!
        assert mid_r.x() > 600.0, f"Closing child stranded at old x={mid_r.x()} after mother shrank"
        end_r = panel.animatedChildRect(QRectF(0, 0, 0, 0), market_spec, 0.005)
        assert end_r.x() >= small_p.x() - 0.5
        assert end_r.x() + end_r.width() <= small_p.x() + small_p.width() + 0.5
        assert end_r.y() >= small_p.y() - 0.5
        assert end_r.y() + end_r.height() <= small_p.y() + small_p.height() + 0.5
    finally:
        panel.deleteLater()


def test_auto_light_mode_from_surface_luminance(qt_app: Any, tmp_path: Path) -> None:
    """Picking a light surface color automatically switches LayerShellWindow into light mode."""
    from core.paths import AppPaths
    from core.ui.LayerShellWindow import (
        LayerShellWindow,
        compute_effective_surface_luminance,
        is_light_surface_color,
    )

    assert is_light_surface_color("#2b2e35") is False
    assert is_light_surface_color("#0d1017") is False
    assert is_light_surface_color("#e6ebf2") is True
    assert is_light_surface_color("#f5f2eb") is True
    assert compute_effective_surface_luminance("#78808c", panel_tone=0.45, ui_style="tactile_soft") > 0.56
    assert is_light_surface_color("#78808c", panel_tone=0.45, ui_style="tactile_soft") is True

    daemon = CoreDaemon()
    win = LayerShellWindow(
        widget_id="01_clock_pomodoro",
        anchor="top_center",
        qml_entry=AppPaths.SRC_DIR / "widgets" / "w01_clock_pomodoro" / "ClockWidget.qml",
        surface_size=(520, 576),
        rest_primary_size=(520, 260),
        theme_tokens=daemon.theme_tokens,
        shadow_pad=0,
    )
    try:
        win.applyAppearance({"ui_style": "tactile_soft", "surface_color_hex": "#2b2e35", "neuro_panel_tone": 0.0})
        assert win.isLightMode is False
        assert win.textPrimary.name().lower() == "#f8fafc"

        win.applyAppearance({"ui_style": "tactile_soft", "surface_color_hex": "#e8edf5", "neuro_panel_tone": 0.0})
        assert win.isLightMode is True
        assert win.textPrimary.name().lower() == "#090e1a"
        assert win.textSecondary.name().lower() == "#141c2b"
        assert win.textMuted.name().lower() == "#263245"
        assert win.appearanceParams["isLightMode"] is True
        # Bright yellow/gold accents are perceptually deepened in Light Mode for readable contrast
        from PySide6.QtGui import QColor
        adapted_gold = win.adaptColorForLightMode(QColor("#f5b841"))
        adapted_luma = 0.299 * adapted_gold.redF() + 0.587 * adapted_gold.greenF() + 0.114 * adapted_gold.blueF()
        assert adapted_luma <= 0.40, f"Expected deepened light-mode accent, got {adapted_gold.name()} (L={adapted_luma:.2f})"
        assert win.adaptiveAccent.isValid()
        aa_luma = 0.299 * win.adaptiveAccent.redF() + 0.587 * win.adaptiveAccent.greenF() + 0.114 * win.adaptiveAccent.blueF()
        assert aa_luma <= 0.40

        # Separate Dark Glass & Light Glass profiles via SettingsHubService
        daemon = CoreDaemon()
        svc = SettingsHubService("09_settings_hub", daemon, config_path=tmp_path / "config.json", enable_tray=False)
        svc.update_appearance_param("ui_style", "glassy")
        assert svc.bridge.glassLightMode is False
        svc.update_appearance_param("glass_gain", 0.55)
        svc.update_appearance_param("contrast", 1.25)

        # Toggle to Light Glass -> loads light defaults (high gain, low contrast) and saves independently
        svc.update_appearance_param("glass_light_mode", True)
        assert svc.bridge.glassLightMode is True
        assert svc.bridge.glassGain > 1.2
        assert svc.bridge.contrast < 0.85
        svc.update_appearance_param("glass_gain", 1.55)
        svc.update_appearance_param("contrast", 0.62)

        win.applyAppearance(svc.config["appearance"])
        assert win.isLightMode is True

        # Toggle back to Dark Glass -> restores exact saved Dark Glass tuning (0.55 gain, 1.25 contrast)
        svc.update_appearance_param("glass_light_mode", False)
        assert svc.bridge.glassLightMode is False
        assert pytest.approx(svc.bridge.glassGain, abs=1e-3) == 0.55
        assert pytest.approx(svc.bridge.contrast, abs=1e-3) == 1.25

        # Toggle back to Light Glass -> restores exact saved Light Glass tuning (1.55 gain, 0.62 contrast)
        svc.update_appearance_param("glass_light_mode", True)
        assert pytest.approx(svc.bridge.glassGain, abs=1e-3) == 1.55
        assert pytest.approx(svc.bridge.contrast, abs=1e-3) == 0.62
    finally:
        win.close()



