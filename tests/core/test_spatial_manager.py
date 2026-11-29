"""Tests for SpatialManager inter-zone Mitosis auto-tuck rules."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from core.daemon.ipc_bus import IpcBus
from core.daemon.spatial_manager import Rect, SpatialManager


class TestSpatialManager(unittest.IsolatedAsyncioTestCase):
    async def test_all_four_documented_collision_rules(self) -> None:
        bus = IpcBus()
        cmds: list[dict] = []
        bus.subscribe("layout_cmd", lambda _t, p: cmds.append(p))
        sm = SpatialManager(ipc_bus=bus)

        # 1. 07 AI downward W3 -> auto-tucks 06 Music to W1c
        affected = await sm.notify_expand("w07_ai_w3")
        self.assertEqual(affected, {"06_music_player": "mini_tucked"})
        self.assertEqual(sm.get_widget_mode("06_music_player"), "mini_tucked")
        self.assertTrue(sm.is_tucked("06_music_player"))

        restored = await sm.notify_collapse("w07_ai_w3")
        self.assertEqual(restored, {"06_music_player": "expanded"})
        self.assertFalse(sm.is_tucked("06_music_player"))

        # 2. 04 Steam dual-down -> auto-tucks 07 AI
        await sm.notify_expand("w04_steam:dual_down")
        self.assertEqual(sm.get_widget_mode("07_ai_assistant"), "mini_tucked")
        await sm.notify_collapse("w04_steam:dual_down")
        self.assertEqual(sm.get_widget_mode("07_ai_assistant"), "expanded")

        # 3 & 4. Reference-counted dual trigger on 01 Clock (05 Market + 03 osu! W2)
        await sm.notify_expand("w05_market:expanded")
        await sm.notify_expand("w03_osu:W2")
        self.assertEqual(sm.get_widget_mode("01_clock_pomodoro"), "mini_tucked")

        # Collapsing ONLY Market must keep Clock tucked while osu! W2 is still open
        restored_partial = await sm.notify_collapse("w05_market:expanded")
        self.assertEqual(restored_partial, {})
        self.assertEqual(sm.get_widget_mode("01_clock_pomodoro"), "mini_tucked")

        # Collapsing osu! W2 restores Clock cleanly
        restored_final = await sm.notify_collapse("w03_osu:W2")
        self.assertEqual(restored_final, {"01_clock_pomodoro": "expanded"})
        self.assertGreaterEqual(len(cmds), 6)

    async def test_dynamic_rect_intersection_fallback(self) -> None:
        sm = SpatialManager()
        ai_w3 = Rect(32, 1096, 405, 110)
        music_w1 = Rect(32, 1168, 520, 240)
        self.assertTrue(ai_w3.intersects(music_w1))

        affected = await sm.notify_expand(
            "custom_widget:W2",
            expanded_rect=ai_w3,
            neighbor_rects={"neighbor_x": music_w1, "far_away": Rect(2000, 32, 200, 200)},
        )
        self.assertEqual(affected, {"neighbor_x": "mini_tucked"})

    async def test_hidden_widget_never_tucks_visible_neighbor(self) -> None:
        sm = SpatialManager()
        await sm.set_widget_visible("06_music_player", True)
        await sm.set_widget_visible("07_ai_assistant", False)

        # Hidden AI expanding W3 must NOT retract visible Music
        affected = await sm.notify_expand("07_ai_assistant:W3")
        self.assertEqual(affected, {})
        self.assertEqual(sm.get_widget_mode("06_music_player"), "expanded")
        self.assertFalse(sm.is_tucked("06_music_player"))

        # Once AI is visible, expanding W3 tucks Music; hiding AI immediately restores Music
        await sm.set_widget_visible("07_ai_assistant", True)
        affected_vis = await sm.notify_expand("07_ai_assistant:W3")
        self.assertEqual(affected_vis, {"06_music_player": "mini_tucked"})
        restored = await sm.set_widget_visible("07_ai_assistant", False)
        self.assertEqual(restored, {"06_music_player": "expanded"})
        self.assertFalse(sm.is_tucked("06_music_player"))


if __name__ == "__main__":
    unittest.main()

