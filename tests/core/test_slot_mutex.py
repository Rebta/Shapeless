"""Tests for Top-Left 4-widget Mutual Exclusion & 4-dot Pager Controller."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from core.daemon.ipc_bus import IpcBus
from core.daemon.slot_mutex import TopLeftSlotMutex


class TestSlotMutex(unittest.IsolatedAsyncioTestCase):
    async def test_activate_and_cycle_wrap(self) -> None:
        bus = IpcBus()
        events: list[dict] = []
        bus.subscribe("slot_changed", lambda _t, p: events.append(p))

        mutex = TopLeftSlotMutex(ipc_bus=bus)
        self.assertEqual(mutex.active_slot_id, "02_anime_planning")
        self.assertEqual(mutex.visible_widgets, ["02_anime_planning"])

        # Activate w03 using short alias -> deactivates w02
        await mutex.activate("w03")
        self.assertEqual(mutex.active_slot_id, "03_osu_profile")
        self.assertEqual(mutex.visible_widgets, ["03_osu_profile"])
        self.assertEqual(events[-1]["previous_slot_id"], "02_anime_planning")

        # Cycle wraps 03 -> 04 -> 08 -> 02
        self.assertEqual(await mutex.cycle(1), "04_steam_releases")
        self.assertEqual(await mutex.cycle(1), "08_mailbox_notifications")
        self.assertEqual(await mutex.cycle(1), "02_anime_planning")
        self.assertEqual(await mutex.cycle(-1), "08_mailbox_notifications")

    async def test_badge_pulse_and_preemption_dnd(self) -> None:
        mutex = TopLeftSlotMutex()
        pager = mutex.set_badge("w08", count=3, urgent=False)
        slot_08 = next(s for s in pager["slots"] if s["widget_id"] == "08_mailbox_notifications")
        self.assertTrue(slot_08["has_pulse"])
        self.assertEqual(slot_08["badge_count"], 3)

        # Under Focus DND, non-urgent preemption is suppressed
        mutex.set_focus_dnd(True)
        self.assertFalse(await mutex.preempt_temporarily("w08", duration_s=0.05, urgent=False))
        self.assertEqual(mutex.active_slot_id, "02_anime_planning")

        # Urgent preemption still passes and reverts automatically
        self.assertTrue(await mutex.preempt_temporarily("w08", duration_s=0.05, urgent=True))
        self.assertEqual(mutex.active_slot_id, "08_mailbox_notifications")
        await asyncio.sleep(0.10)
        self.assertEqual(mutex.active_slot_id, "02_anime_planning")


class TestClusterLiquidGlassMorph(unittest.TestCase):
    def test_top_left_cluster_morph_handoff_interpolates_rect_without_crossfade(self) -> None:
        import os
        import tempfile
        import time

        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QGuiApplication

        from core.daemon.daemon import CoreDaemon
        from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault
        from core.ui.LayerShellWindow import LayerShellWindow

        app = QGuiApplication.instance() or QGuiApplication([])
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = CoreDaemon(socket_path=tmp / "d.sock", config_path=tmp / "c.json")
            daemon.secrets_vault = SecretsVault(backend=InMemorySecretBackend())
            plugins = {p.widget_id: p for p in daemon.discover_plugins() if p.slot_group == "top_left_mutex"}
            self.assertEqual(
                set(plugins.keys()),
                {"02_anime_planning", "03_osu_profile", "04_steam_releases", "08_mailbox_notifications"},
            )
            env = (
                max((p.surface_size or p.expanded_size)[0] for p in plugins.values()),
                max((p.surface_size or p.expanded_size)[1] for p in plugins.values()),
            )
            anime = LayerShellWindow(
                widget_id="02_anime_planning",
                anchor="top_left",
                qml_entry=plugins["02_anime_planning"].qml_entry,
                surface_size=env,
                rest_primary_size=plugins["02_anime_planning"].expanded_size,
                theme_tokens=daemon.theme_tokens,
                wallpaper_provider=daemon.wallpaper_provider,
            )
            osu = LayerShellWindow(
                widget_id="03_osu_profile",
                anchor="top_left",
                qml_entry=plugins["03_osu_profile"].qml_entry,
                surface_size=env,
                rest_primary_size=plugins["03_osu_profile"].expanded_size,
                theme_tokens=daemon.theme_tokens,
                wallpaper_provider=daemon.wallpaper_provider,
            )
            try:
                self.assertEqual(anime.errors(), [])
                self.assertEqual(osu.errors(), [])
                anime.show()
                app.processEvents()

                handoffs: list[tuple[float, float]] = []

                def _on_handoff(mid_rect) -> None:
                    handoffs.append((mid_rect.width(), mid_rect.height()))
                    osu.start_morph_in(mid_rect, direction=1, duration_ms=100)
                    anime.clear_morph()
                    anime.hide()

                anime.start_morph_out(
                    osu.rest_primary_rect(),
                    direction=1,
                    duration_ms=45,
                    on_handoff=_on_handoff,
                )
                # Glass itself must stay 100% opaque (no weird window crossfade)
                self.assertAlmostEqual(anime._visual_opacity, 1.0, places=3)

                deadline = time.monotonic() + 0.45
                while time.monotonic() < deadline and (anime.isVisible() or osu.is_morphing()):
                    app.processEvents()
                    time.sleep(0.01)

                self.assertEqual(len(handoffs), 1)
                mid_w, mid_h = handoffs[0]
                self.assertGreater(mid_w, 540.0)
                self.assertLess(mid_w, 620.0)
                self.assertGreater(mid_h, 280.0)
                self.assertLess(mid_h, 360.0)
                self.assertFalse(anime.isVisible())
                self.assertTrue(osu.isVisible())
                self.assertFalse(osu.is_morphing())
                self.assertAlmostEqual(osu._visual_opacity, 1.0, places=3)
                self.assertAlmostEqual(osu._morph_content_opacity, 1.0, places=3)
            finally:
                anime.close()
                osu.close()


if __name__ == "__main__":
    unittest.main()

