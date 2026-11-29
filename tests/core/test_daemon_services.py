"""Tests for Scheduler, AudioCoordinator, SecretsVault, and CoreDaemon KWin hooks."""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from core.daemon.audio_coordinator import AudioCoordinator
from core.daemon.daemon import CoreDaemon
from core.daemon.scheduler import WidgetScheduler
from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault


class TestDaemonServices(unittest.IsolatedAsyncioTestCase):
    async def test_scheduler_windows_and_manual_override(self) -> None:
        sched = WidgetScheduler()
        # Market rule: 08:00-22:00 Mon-Fri
        monday_noon = datetime(2026, 11, 16, 12, 0)  # Monday
        monday_late = datetime(2026, 11, 16, 23, 0)  # Monday night
        sunday_noon = datetime(2026, 11, 22, 12, 0)  # Sunday

        self.assertTrue(sched.evaluate_widget("05_market_portfolio", monday_noon))
        self.assertFalse(sched.evaluate_widget("05_market_portfolio", monday_late))
        self.assertFalse(sched.evaluate_widget("05_market_portfolio", sunday_noon))

        # Manual override persists during same window, expires after boundary flip
        sched.set_manual_override("05_market_portfolio", False, now=monday_noon)
        self.assertFalse(sched.evaluate_widget("05_market_portfolio", monday_noon))
        self.assertFalse(sched.evaluate_widget("05_market_portfolio", monday_late))
        # Back into active window next day -> override expired, schedule resumes
        tuesday_noon = datetime(2026, 11, 17, 12, 0)
        self.assertTrue(sched.evaluate_widget("05_market_portfolio", tuesday_noon))

    async def test_audio_coordinator_refcounted_ducking_and_osu_bypass(self) -> None:
        applied: list[float] = []

        async def fake_applier(gain: float) -> None:
            applied.append(gain)

        ac = AudioCoordinator(gain_applier=fake_applier)
        self.assertAlmostEqual(await ac.request_duck("ai_tts", 0.30), 0.30)
        self.assertAlmostEqual(await ac.request_duck("osu_preview", 0.20), 0.20)
        self.assertAlmostEqual(await ac.release_duck("osu_preview"), 0.30)
        self.assertAlmostEqual(await ac.release_duck("ai_tts"), 1.0)
        self.assertEqual(applied, [0.30, 0.20, 0.30, 1.0])

        # osu! fullscreen skips ai_tts ducking
        ac.set_osu_fullscreen(True)
        self.assertAlmostEqual(await ac.request_duck("ai_tts", 0.30), 1.0)

    async def test_secrets_vault_roundtrip(self) -> None:
        vault = SecretsVault(backend=InMemorySecretBackend())
        await vault.set_secret("pepperstone", "access_token", "tok_secret_123")
        self.assertEqual(await vault.get_secret("pepperstone", "access_token"), "tok_secret_123")
        await vault.delete_secret("pepperstone", "access_token")
        self.assertIsNone(await vault.get_secret("pepperstone", "access_token"))

    async def test_core_daemon_kwin_fullscreen_broadcast(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = CoreDaemon(
                socket_path=Path(td) / "daemon.sock",
                config_path=Path(td) / "config.json",
            )
            fs_events: list[dict] = []
            daemon.ipc_bus.subscribe("fullscreen_changed", lambda _t, p: fs_events.append(p))

            await daemon.handle_kwin_geometry_update(
                rects=[{"x": 0, "y": 0, "w": 2560, "h": 1440}],
                is_fullscreen=True,
                active_app_class="osu!",
            )
            self.assertEqual(len(fs_events), 1)
            self.assertTrue(fs_events[0]["is_fullscreen"])
            self.assertTrue(fs_events[0]["is_osu"])


if __name__ == "__main__":
    unittest.main()

