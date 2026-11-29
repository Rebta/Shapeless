"""Comprehensive tests for Widget 01 (Clock + Pomodoro)."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
# pytest without --import-mode=importlib binds `widgets` to tests/widgets/__init__.py;
# extend __path__ so `widgets.w01_clock_pomodoro` also resolves from src/widgets/.
if "widgets" in sys.modules and "tests/widgets" in str(
    getattr(sys.modules["widgets"], "__file__", "")
):
    _widgets_pkg = sys.modules["widgets"]
    _src_widgets = str(SRC_DIR / "widgets")
    if hasattr(_widgets_pkg, "__path__") and _src_widgets not in _widgets_pkg.__path__:
        _widgets_pkg.__path__.append(_src_widgets)

from PySide6.QtCore import QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from core.daemon.daemon import CoreDaemon
from core.daemon.theme_watcher import ThemeTokens
from core.daemon.wallpaper_provider import WallpaperProvider
from core.paths import AppPaths
from core.ui.LayerShellWindow import AppPathsContext, LayerShellWindow
from widgets.w01_clock_pomodoro import register_widget
from widgets.w01_clock_pomodoro.db import PomodoroDatabase
from widgets.w01_clock_pomodoro.service import ClockPomodoroService, PomodoroPhase


def _make_daemon(tmp_dir: Path) -> CoreDaemon:
    return CoreDaemon(
        socket_path=tmp_dir / "daemon.sock",
        config_path=tmp_dir / "config.json",
    )


class TestW01Database(unittest.TestCase):
    def test_sqlite_task_crud_and_session_counts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "pomodoro.db"
            with PomodoroDatabase(db_path) as db:
                t1 = db.create_task("Write Widget 01", est_cycles=3)
                t2 = db.create_task("Review QML", est_cycles=2)
                self.assertEqual(t1.title, "Write Widget 01")
                self.assertEqual(t1.est_cycles, 3)
                self.assertFalse(t1.completed)

                fetched = db.get_task(t1.id)
                self.assertIsNotNone(fetched)
                assert fetched is not None
                self.assertEqual(fetched.title, "Write Widget 01")

                updated = db.update_task(t1.id, title="Write W01 Core", est_cycles=4)
                assert updated is not None
                self.assertEqual(updated.title, "Write W01 Core")
                self.assertEqual(updated.est_cycles, 4)

                inc = db.increment_task_done_cycles(t1.id, delta=1)
                assert inc is not None
                self.assertEqual(inc.done_cycles, 1)

                toggled = db.toggle_task_completed(t2.id)
                assert toggled is not None
                self.assertTrue(toggled.completed)
                self.assertIsNotNone(toggled.completed_at)
                self.assertEqual(db.get_daily_completed_tasks_count(), 1)

                untoggled = db.toggle_task_completed(t2.id)
                assert untoggled is not None
                self.assertFalse(untoggled.completed)
                self.assertIsNone(untoggled.completed_at)
                self.assertEqual(db.get_daily_completed_tasks_count(), 0)

                toggled = db.toggle_task_completed(t2.id)
                assert toggled is not None
                self.assertTrue(toggled.completed)
                self.assertEqual(db.get_daily_completed_tasks_count(), 1)

                self.assertEqual(len(db.list_tasks(include_completed=True)), 2)
                self.assertEqual(len(db.list_tasks(include_completed=False)), 1)

                self.assertTrue(db.delete_task(t2.id))
                self.assertFalse(db.delete_task(t2.id))
                self.assertIsNone(db.get_task(t2.id))

                db.record_session("FOCUS", 1500, completed=True, task_id=t1.id)
                db.record_session("SHORT_BREAK", 300, completed=True)
                self.assertEqual(db.get_daily_focus_count(), 1)
                self.assertEqual(len(db.list_sessions()), 2)


class TestW01PomodoroService(unittest.IsolatedAsyncioTestCase):
    async def test_state_machine_four_cycle_streak_dnd_and_chime(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            dnd_events: list[dict[str, Any]] = []
            chimes: list[str] = []
            duck_gains: list[float] = []

            async def fake_applier(gain: float) -> None:
                duck_gains.append(gain)

            daemon.audio_coordinator._gain_applier = fake_applier  # type: ignore[attr-defined]
            daemon.ipc_bus.subscribe("focus_dnd", lambda _t, p: dnd_events.append(p))

            async def fake_chime(phase: str) -> None:
                chimes.append(phase)

            svc = ClockPomodoroService(
                widget_id="01_clock_pomodoro",
                daemon=daemon,
                db_path=tmp / "pomodoro.db",
                focus_duration_s=3,
                short_break_duration_s=2,
                long_break_duration_s=4,
                cycles_before_long_break=4,
                chime_player=fake_chime,
            )
            await svc.start()
            try:
                task = svc.create_task("Implement Pomodoro", est_cycles=2)
                self.assertEqual(svc.phase, PomodoroPhase.IDLE)
                self.assertEqual(svc.current_cycle, 1)

                # Run 4 focus cycles to reach LONG_BREAK
                for cycle in range(1, 5):
                    await svc.start_focus()
                    self.assertEqual(svc.phase, PomodoroPhase.FOCUS)
                    self.assertTrue(svc.is_running)
                    self.assertTrue(dnd_events[-1]["active"])
                    self.assertTrue(daemon.slot_mutex._focus_dnd)

                    await svc.tick(3)
                    expected_break = (
                        PomodoroPhase.LONG_BREAK if cycle == 4 else PomodoroPhase.SHORT_BREAK
                    )
                    self.assertEqual(svc.phase, expected_break)
                    self.assertEqual(svc.streak_count, cycle)
                    self.assertFalse(dnd_events[-1]["active"])
                    self.assertFalse(daemon.slot_mutex._focus_dnd)

                    # Complete the break
                    break_dur = 4 if cycle == 4 else 2
                    await svc.tick(break_dur)
                    self.assertEqual(svc.phase, PomodoroPhase.IDLE)

                # After 4th cycle + long break, streak resets to 0 and daily count is 4
                self.assertEqual(svc.streak_count, 0)
                self.assertEqual(svc.daily_completed_count, 4)
                refreshed_task = svc.db.get_task(task.id)
                assert refreshed_task is not None
                self.assertEqual(refreshed_task.done_cycles, 4)

                # Chime played 8 times (4 focus + 4 breaks) and ducking requested/released cleanly
                self.assertEqual(len(chimes), 8)
                self.assertAlmostEqual(daemon.audio_coordinator.current_gain, 1.0)
                self.assertEqual(duck_gains[0], 0.55)
                self.assertEqual(duck_gains[1], 1.0)
            finally:
                await svc.stop()

    async def test_pause_skip_reset_and_layout_cmd(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            dnd_events: list[dict[str, Any]] = []
            daemon.ipc_bus.subscribe("focus_dnd", lambda _t, p: dnd_events.append(p))

            svc = ClockPomodoroService(
                widget_id="01_clock_pomodoro",
                daemon=daemon,
                db_path=tmp / "pomodoro.db",
                focus_duration_s=10,
                short_break_duration_s=5,
            )
            await svc.start()
            try:
                await svc.start_focus()
                self.assertTrue(dnd_events[-1]["active"])

                await svc.pause()
                self.assertFalse(svc.is_running)
                self.assertEqual(svc.phase, PomodoroPhase.FOCUS)
                self.assertFalse(dnd_events[-1]["active"])

                await svc.toggle_play_pause()
                self.assertTrue(svc.is_running)
                self.assertTrue(dnd_events[-1]["active"])

                await svc.skip()
                self.assertEqual(svc.phase, PomodoroPhase.SHORT_BREAK)
                self.assertFalse(dnd_events[-1]["active"])

                await svc.reset()
                self.assertEqual(svc.phase, PomodoroPhase.IDLE)
                self.assertFalse(svc.is_running)
                self.assertEqual(svc.remaining_seconds, 10)

                # SpatialManager mini_tucked / expanded layout commands
                await daemon.ipc_bus.push_layout_cmd("01_clock_pomodoro", mode="mini_tucked")
                self.assertTrue(svc.bridge.isCompact)
                await daemon.ipc_bus.push_layout_cmd("01_clock_pomodoro", mode="expanded")
                self.assertFalse(svc.bridge.isCompact)
            finally:
                await svc.stop()

    async def test_sqlite_persistence_across_service_restart_and_actions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            db_path = tmp / "pomodoro.db"
            daemon1 = _make_daemon(tmp)

            svc1 = ClockPomodoroService(
                widget_id="01_clock_pomodoro",
                daemon=daemon1,
                db_path=db_path,
                focus_duration_s=2,
            )
            await svc1.start()
            res = await svc1.handle_action("add_task", {"title": "Persist Me", "est_cycles": 3})
            self.assertTrue(res["ok"])
            task_id = res["task"]["id"]
            await svc1.handle_action("start", {})
            await svc1.tick(2)
            await svc1.stop()

            # Restart with a fresh CoreDaemon & ClockPomodoroService pointing at same SQLite file
            daemon2 = _make_daemon(tmp)
            svc2 = ClockPomodoroService(
                widget_id="01_clock_pomodoro",
                daemon=daemon2,
                db_path=db_path,
            )
            await svc2.start()
            try:
                tasks_res = await svc2.handle_action("list_tasks", {})
                self.assertTrue(tasks_res["ok"])
                self.assertEqual(len(tasks_res["tasks"]), 1)
                self.assertEqual(tasks_res["tasks"][0]["title"], "Persist Me")
                self.assertEqual(tasks_res["tasks"][0]["done_cycles"], 1)
                self.assertEqual(svc2.daily_completed_count, 1)

                toggled = await svc2.handle_action("toggle_task", {"task_id": task_id})
                self.assertTrue(toggled["task"]["completed"])
                self.assertEqual(svc2.daily_tasks_completed_count, 1)
                self.assertEqual(svc2.bridge.dailyTasksCompletedCount, 1)

                deleted = await svc2.handle_action("delete_task", {"task_id": task_id})
                self.assertTrue(deleted["deleted"])
                self.assertEqual(svc2.daily_tasks_completed_count, 0)
            finally:
                await svc2.stop()

    async def test_core_daemon_plugin_discovery_and_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            plugins = daemon.discover_plugins()
            ids = [p.widget_id for p in plugins]
            self.assertIn("01_clock_pomodoro", ids)

            plugin = daemon.plugins["01_clock_pomodoro"]
            self.assertEqual(plugin.anchor, "top_center")
            self.assertIsNone(plugin.slot_group)
            self.assertEqual(plugin.default_keybind, "Meta+F1")
            self.assertEqual(plugin.expanded_size, (520, 260))
            self.assertEqual(plugin.compact_size, (392, 112))
            self.assertEqual(plugin.surface_size, (520, 576))
            self.assertTrue(plugin.qml_entry.exists())

            # Direct register_widget check
            direct = register_widget(daemon)
            self.assertEqual(direct.widget_id, "01_clock_pomodoro")

            xdg_data = tmp / "xdg_data"
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(xdg_data)}):
                svc = await plugin.create_service(daemon)
                self.assertEqual(svc.db.db_path, xdg_data / "smart-widgets" / "pomodoro.db")
                ctx_objs = svc.get_qml_context_objects()
                self.assertIn("ClockService", ctx_objs)
                await svc.start()
                await svc.stop()


class TestW01QmlCompilation(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def test_clock_widget_qml_compiles_with_zero_errors_and_no_unicode_icons(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            svc = ClockPomodoroService(
                widget_id="01_clock_pomodoro",
                daemon=daemon,
                db_path=tmp / "pomodoro.db",
            )
            svc.create_task("QML Render Test", est_cycles=2)

            qml_path = (
                AppPaths.SRC_DIR / "widgets" / "w01_clock_pomodoro" / "ClockWidget.qml"
            )
            qml_source = qml_path.read_text(encoding="utf-8")
            # Enforce Zero Special Unicode Icon Characters rule (all characters must be ASCII)
            non_ascii = [ch for ch in qml_source if ord(ch) > 127]
            self.assertEqual(non_ascii, [], f"Non-ASCII characters found in ClockWidget.qml: {non_ascii}")

            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            engine.rootContext().setContextProperty("AppPaths", AppPathsContext())
            engine.rootContext().setContextProperty("ThemeTokens", ThemeTokens())
            engine.rootContext().setContextProperty("WidgetId", "01_clock_pomodoro")
            for k, v in svc.get_qml_context_objects().items():
                engine.rootContext().setContextProperty(k, v)

            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
            errors = [e.toString() for e in comp.errors()]
            self.assertEqual(errors, [], f"QML compilation errors: {errors}")

            obj = comp.create()
            self.assertIsNotNone(obj, f"Failed to instantiate ClockWidget.qml: {comp.errorString()}")
            assert obj is not None
            self.assertEqual(obj.property("width"), 520)
            self.assertEqual(obj.property("height"), 576)
            obj.deleteLater()
            svc.db.close()

    def test_layer_shell_window_hosts_clock_widget_and_compact_mask(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            daemon = _make_daemon(tmp)
            svc = ClockPomodoroService(
                widget_id="01_clock_pomodoro",
                daemon=daemon,
                db_path=tmp / "pomodoro.db",
            )
            qml_path = (
                AppPaths.SRC_DIR / "widgets" / "w01_clock_pomodoro" / "ClockWidget.qml"
            )
            win = LayerShellWindow(
                widget_id="01_clock_pomodoro",
                anchor="top_center",
                qml_entry=qml_path,
                surface_size=(520, 576),
                theme_tokens=ThemeTokens(),
                wallpaper_provider=WallpaperProvider(),
                extra_context=svc.get_qml_context_objects(),
            )
            self.assertEqual(win.errors(), [], f"LayerShellWindow QML errors: {win.errors()}")
            self.assertEqual(win.mask().boundingRect().width(), 520)
            self.assertEqual(win.mask().boundingRect().height(), 260)

            svc.bridge.set_compact_internal(True)
            QGuiApplication.processEvents()
            self.assertTrue(win.dynamicGlassMode)
            self.assertFalse(win.property("kwinBlurEnabled"))
            self.assertEqual(win.mask().boundingRect().width(), 392)
            self.assertEqual(win.mask().boundingRect().height(), 112)
            win.close()
            svc.db.close()


if __name__ == "__main__":
    unittest.main()
