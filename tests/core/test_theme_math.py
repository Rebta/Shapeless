"""Tests for KDE Accent parsing & exact #e8c02e Gamma-Gain / HSV Bubble Color Math."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from core.daemon.theme_watcher import (
    AI_BUBBLE_FILL_RGBA,
    AI_BUBBLE_OUTLINE_RGBA,
    REFERENCE_KDE_ACCENT,
    ThemeTokens,
    derive_user_bubble_colors,
    parse_gtk_accent,
    parse_kdeglobals_accent,
)


class TestThemeMath(unittest.TestCase):
    def test_exact_reference_kde_accent_bubble_math(self) -> None:
        result = derive_user_bubble_colors(REFERENCE_KDE_ACCENT)
        self.assertEqual(result["kde_accent_hex"], "#e8c02e")
        # Exact verified fill (89, 64, 6, 192) & outline (227, 191, 73, 255)
        self.assertEqual(result["fill_rgba"], (89, 64, 6, 192))
        self.assertEqual(result["fill_hex"], "#594006")
        self.assertEqual(result["outline_rgba"], (227, 191, 73, 255))
        self.assertEqual(result["outline_hex"], "#e3bf49")

    def test_fixed_ai_violet_palette(self) -> None:
        self.assertEqual(AI_BUBBLE_FILL_RGBA, (50, 17, 79, 206))
        self.assertEqual(AI_BUBBLE_OUTLINE_RGBA, (160, 156, 240, 255))

    def test_kdeglobals_and_gtk_parsers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            kde_file = Path(td) / "kdeglobals"
            kde_file.write_text("[General]\nAccentColor=232,192,46\n", encoding="utf-8")
            self.assertEqual(parse_kdeglobals_accent(kde_file), (232, 192, 46))

            gtk_file = Path(td) / "colors.css"
            gtk_file.write_text("@define-color accent_color #38bdf8;\n", encoding="utf-8")
            self.assertEqual(parse_gtk_accent(gtk_file), (56, 189, 248))

    def test_theme_tokens_qobject_emits_signal(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "nonexistent"
            tokens = ThemeTokens(kdeglobals_path=missing, gtk_css_path=missing)
            self.assertEqual(tokens.snapshot.user_bubble_fill, (89, 64, 6, 192))

            fired: list[bool] = []
            tokens.paletteChanged.connect(lambda: fired.append(True))
            tokens.set_accent_rgb((56, 189, 248))
            self.assertEqual(len(fired), 1)
            self.assertEqual(tokens.accentColor.red(), 56)
            self.assertEqual(tokens.aiBubbleFill.getRgb(), AI_BUBBLE_FILL_RGBA)


if __name__ == "__main__":
    unittest.main()

