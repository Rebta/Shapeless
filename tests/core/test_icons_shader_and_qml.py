"""Tests for SVG icon inventory, compiled .qsb shader, KWin manifest, and PySide6 QML loading."""
from __future__ import annotations

import json
import os
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from core.daemon.theme_watcher import ThemeTokens
from core.daemon.wallpaper_provider import WallpaperProvider
from core.paths import AppPaths
from core.ui.LayerShellWindow import AppPathsContext, LayerShellWindow


class TestIconsShaderAndQml(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def test_all_documented_svg_icons_exist_and_parse(self) -> None:
        readme = (AppPaths.ICONS_DIR / "README.md").read_text(encoding="utf-8")
        expected_icons = re.findall(r"`([a-z0-9_]+\.svg)`", readme)
        self.assertGreaterEqual(len(expected_icons), 37)
        for fname in expected_icons:
            svg_path = AppPaths.ICONS_DIR / fname
            self.assertTrue(svg_path.exists(), f"Missing icon: {fname}")
            root = ET.fromstring(svg_path.read_text(encoding="utf-8"))
            self.assertTrue(root.tag.endswith("svg"), f"Invalid SVG root in {fname}")

    def test_compiled_qsb_shader_and_kwin_metadata_exist(self) -> None:
        qsb_path = AppPaths.SHADERS_DIR / "glass_mitosis.frag.qsb"
        self.assertTrue(qsb_path.exists(), "Missing compiled glass_mitosis.frag.qsb")
        self.assertGreater(qsb_path.stat().st_size, 1024)

        kwin_meta = AppPaths.KWIN_TRACKER_DIR / "metadata.json"
        meta = json.loads(kwin_meta.read_text(encoding="utf-8"))
        self.assertEqual(meta["KPackageStructure"], "KWin/Script")
        self.assertTrue((AppPaths.KWIN_TRACKER_DIR / "main.js").exists())

    def test_qml_core_components_compile_without_errors(self) -> None:
        engine = QQmlEngine()
        engine.addImportPath(str(AppPaths.UI_DIR))
        engine.addImageProvider("wallpaper", WallpaperProvider())
        engine.rootContext().setContextProperty("AppPaths", AppPathsContext())
        engine.rootContext().setContextProperty("ThemeTokens", ThemeTokens())
        engine.rootContext().setContextProperty("WidgetId", "test_widget")

        for qml_name in ("SvgIcon.qml", "RefractivePanel.qml", "TopLeftSlotPager.qml"):
            qml_file = AppPaths.UI_DIR / qml_name
            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_file)))
            errors = [e.toString() for e in comp.errors()]
            self.assertEqual(errors, [], f"QML errors in {qml_name}: {errors}")
            obj = comp.create()
            self.assertIsNotNone(obj, f"Failed to instantiate {qml_name}")
            obj.deleteLater()

    def test_layer_shell_window_input_mask_and_fullscreen_passthrough(self) -> None:
        tokens = ThemeTokens()
        wp = WallpaperProvider()
        win = LayerShellWindow(
            widget_id="test_panel",
            anchor="top_left",
            qml_entry=AppPaths.UI_DIR / "RefractivePanel.qml",
            surface_size=(600, 400),
            theme_tokens=tokens,
            wallpaper_provider=wp,
        )
        win.updateInputRects([{"x": 0, "y": 0, "width": 300, "height": 200}])
        self.assertFalse(win.mask().isEmpty())
        self.assertEqual(win.mask().boundingRect().width(), 300)

        # Fullscreen game passthrough -> empty mask
        win.setFullscreenPassthrough(True)
        self.assertTrue(win.mask().isEmpty())
        win.setFullscreenPassthrough(False)
        self.assertFalse(win.mask().isEmpty())

        # Compact mode uses native GPU frosted glass (never inherits KWin blur)
        win.setCompactMode(True)
        self.assertEqual(win.property("layerShellLayer"), "top")
        self.assertTrue(win.dynamicGlassMode)
        self.assertFalse(win.property("kwinBlurEnabled"))
        win.close()


if __name__ == "__main__":
    unittest.main()

