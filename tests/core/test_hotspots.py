"""Unit tests for velocity- and dwell-gated dual-layer mouse hotspots."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from core.paths import AppPaths
from core.ui.EdgeHotspotWindow import _HotspotBridge


class TestVelocityGatedHotspots(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def test_fast_flick_across_edge_strip_never_triggers(self) -> None:
        now = [10.0]
        fired: list[tuple[str, str]] = []
        bridge = _HotspotBridge(
            "left_center",
            "edge_strip",
            lambda z, m: fired.append((z, m)),
            clock=lambda: now[0],
            use_timer=False,
        )

        # Mouse flicks at 1500 px/s across the 12px strip in 8ms and exits to other monitor
        bridge.setHovered(True, 11.0, 120.0)
        now[0] += 0.004
        bridge.notifyMoved(5.0, 120.0)
        bridge.evaluate()
        now[0] += 0.004
        bridge.notifyMoved(0.0, 120.0)
        bridge.evaluate()
        bridge.setHovered(False, 0.0, 120.0)

        now[0] += 0.50
        bridge.evaluate()
        self.assertEqual(fired, [])

    def test_fast_sweep_across_desktop_area_never_triggers(self) -> None:
        now = [20.0]
        fired: list[tuple[str, str]] = []
        bridge = _HotspotBridge(
            "top_left",
            "desktop_area",
            lambda z, m: fired.append((z, m)),
            clock=lambda: now[0],
            use_timer=False,
        )

        # Cursor sweeps across 540px wide desktop area at ~1200 px/s (takes 450ms total)
        bridge.setHovered(True, 0.0, 100.0)
        for step in range(1, 31):
            now[0] += 0.015  # 15ms per step -> 18px per step = 1200 px/s
            bridge.notifyMoved(step * 18.0, 100.0)
            bridge.evaluate()
        bridge.setHovered(False, 540.0, 100.0)
        self.assertEqual(fired, [])

    def test_slow_deliberate_hover_triggers_once(self) -> None:
        now = [30.0]
        fired: list[tuple[str, str]] = []
        bridge = _HotspotBridge(
            "top_left",
            "desktop_area",
            lambda z, m: fired.append((z, m)),
            clock=lambda: now[0],
            use_timer=False,
        )

        # Slow glide at ~100 px/s (<= 280 px/s threshold)
        bridge.setHovered(True, 50.0, 50.0)
        for step in range(1, 8):
            now[0] += 0.03  # 30ms -> 3px = 100 px/s
            bridge.notifyMoved(50.0 + step * 3.0, 50.0)
            bridge.evaluate()

        self.assertEqual(fired, [("top_left", "desktop_area")])

        # Staying hovered must not re-fire until exit + re-enter
        now[0] += 0.50
        bridge.evaluate()
        self.assertEqual(len(fired), 1)

    def test_fast_entry_followed_by_stop_triggers_after_dwell(self) -> None:
        now = [40.0]
        fired: list[tuple[str, str]] = []
        bridge = _HotspotBridge(
            "bottom_left",
            "edge_strip",
            lambda z, m: fired.append((z, m)),
            clock=lambda: now[0],
            use_timer=False,
        )

        # Fast entry into the edge strip
        bridge.setHovered(True, 50.0, 10.0)
        now[0] += 0.01
        bridge.notifyMoved(35.0, 2.0)  # ~1700 px/s -> resets calm timer
        bridge.evaluate()
        self.assertEqual(fired, [])

        # Cursor stops at the screen edge: still_decay (80ms) + edge dwell (130ms) = 210ms
        now[0] += 0.10
        bridge.evaluate()
        self.assertEqual(fired, [])

        now[0] += 0.15
        bridge.evaluate()
        self.assertEqual(fired, [("bottom_left", "edge_strip")])

    def test_hotspot_sensor_qml_compiles_cleanly(self) -> None:
        engine = QQmlEngine()
        bridge = _HotspotBridge("top_left", "edge_strip", lambda _z, _m: None, use_timer=False)
        engine.rootContext().setContextProperty("HotspotBridge", bridge)
        comp = QQmlComponent(engine, QUrl.fromLocalFile(str(AppPaths.UI_DIR / "HotspotSensor.qml")))
        errors = [e.toString() for e in comp.errors()]
        self.assertEqual(errors, [], f"HotspotSensor.qml errors: {errors}")
        obj = comp.create()
        self.assertIsNotNone(obj)
        assert obj is not None
        obj.deleteLater()

    def test_apply_settings_updates_dwell_speed_and_reset_hover(self) -> None:
        now = [50.0]
        fired: list[tuple[str, str]] = []
        bridge = _HotspotBridge(
            "top_right",
            "edge_strip",
            lambda z, m: fired.append((z, m)),
            clock=lambda: now[0],
            use_timer=False,
        )
        # Increase dwell to 400ms and allow speed up to 600 px/s
        bridge.apply_settings(dwell_ms=400, max_speed_px_s=600)
        self.assertAlmostEqual(bridge.dwell_seconds, 0.4, places=3)
        self.assertAlmostEqual(bridge.max_speed_px_s, 600.0, places=1)

        bridge.setHovered(True, 10.0, 5.0)
        # Move at 450 px/s (would have been rejected at default 280 px/s, allowed at 600 px/s)
        now[0] += 0.02
        bridge.notifyMoved(19.0, 5.0)
        now[0] += 0.20  # 220ms total < 400ms dwell -> should NOT fire yet
        self.assertFalse(bridge.evaluate())
        self.assertEqual(fired, [])

        # Reset hover (e.g. fullscreen suppression) cancels pending trigger
        bridge.reset_hover()
        now[0] += 0.50
        self.assertFalse(bridge.evaluate())
        self.assertEqual(fired, [])

        # Re-enter and dwell full 400ms -> fires once
        bridge.setHovered(True, 10.0, 5.0)
        now[0] += 0.41
        self.assertTrue(bridge.evaluate())
        self.assertEqual(fired, [("top_right", "edge_strip")])

    def test_spatial_rules_hotspot_and_fullscreen_config_clamping(self) -> None:
        from widgets.w09_settings_hub.config_store import validate_and_normalize_config

        cfg = validate_and_normalize_config(
            {
                "spatial_rules": {
                    "hotspot_dwell_ms": 5,  # below 20 min
                    "hotspot_max_speed_px_s": 9999,  # above 1500 max
                    "hotspot_fade_out_delay_ms": 2500,
                    "disable_hotspots_in_fullscreen": True,
                    "allow_widgets_over_fullscreen": False,
                }
            }
        )
        sp = cfg["spatial_rules"]
        self.assertEqual(sp["hotspot_dwell_ms"], 20)
        self.assertEqual(sp["hotspot_max_speed_px_s"], 1500)
        self.assertEqual(sp["hotspot_fade_out_delay_ms"], 2500)
        self.assertTrue(sp["disable_hotspots_in_fullscreen"])
        self.assertFalse(sp["allow_widgets_over_fullscreen"])

    def test_layer_shell_overlay_over_fullscreen_layer_promotion(self) -> None:
        from core.daemon.theme_watcher import ThemeTokens
        from core.ui.LayerShellWindow import (
            _LAYER_BOTTOM,
            _LAYER_OVERLAY,
            _LAYER_TOP,
            LayerShellWindow,
        )

        win = LayerShellWindow(
            widget_id="06_music_player",
            anchor="bottom_left",
            qml_entry=AppPaths.UI_DIR / "HotspotSensor.qml",
            surface_size=(300, 120),
            theme_tokens=ThemeTokens(),
            summoned_layer_top=False,
        )
        try:
            self.assertEqual(win._desired_layer(), _LAYER_BOTTOM)
            win.set_summoned_top(True)
            self.assertEqual(win._desired_layer(), _LAYER_TOP)
            win.set_overlay_over_fullscreen(True)
            self.assertEqual(win._desired_layer(), _LAYER_OVERLAY)
            win.set_overlay_over_fullscreen(False)
            self.assertEqual(win._desired_layer(), _LAYER_TOP)
        finally:
            win.close()


if __name__ == "__main__":
    unittest.main()

