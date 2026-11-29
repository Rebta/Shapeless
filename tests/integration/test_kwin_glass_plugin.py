"""Integration tests for the native KWin 6 Shapeless Liquid Glass compositor plugin & handoff."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QUrl, Property, Signal, Slot
from PySide6.QtGui import QGuiApplication, QVector4D
from PySide6.QtQml import QQmlComponent, QQmlEngine

from core.daemon.kwin_glass_client import KWinGlassClient
from core.daemon.theme_watcher import ThemeTokens
from core.paths import AppPaths
from core.ui.LayerShellWindow import LayerShellWindow


@pytest.fixture(scope="module")
def qt_app() -> QGuiApplication:
    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication([])
    return app


class _RecordingGlassClient:
    """In-memory spy for KWinGlassClient used to verify LayerShellWindow <-> QML uniform sync."""

    def __init__(self, available: bool = True) -> None:
        self.available = available
        self.plugin_version = "1.0.0"
        self.pushed: list[dict[str, Any]] = []
        self.removed: list[str] = []
        self.cleared: int = 0

    def push_window_glass(self, **kwargs: Any) -> bool:
        self.pushed.append(dict(kwargs))
        return True

    def remove_window(self, widget_id: str) -> None:
        self.removed.append(widget_id)

    def clear_all(self) -> None:
        self.cleared += 1


class _FakeWidgetHost(QObject):
    compositorGlassChanged = Signal(bool)
    backdropRevisionChanged = Signal()
    backdropUvRectChanged = Signal()
    appearanceChanged = Signal()
    morphChanged = Signal()

    def __init__(self, compositor_active: bool = False) -> None:
        super().__init__()
        self._compositor_active = compositor_active
        self.synced_states: list[dict[str, Any]] = []

    def _get_compositor_active(self) -> bool:
        return self._compositor_active

    def set_compositor_active(self, value: bool) -> None:
        flag = bool(value)
        if flag != self._compositor_active:
            self._compositor_active = flag
            self.compositorGlassChanged.emit(flag)

    compositorGlassActive = Property(bool, _get_compositor_active, notify=compositorGlassChanged)
    shadowPad = Property(int, lambda self: 0, constant=True)
    backdropRevision = Property(int, lambda self: 1, notify=backdropRevisionChanged)
    hasLiveBackdrop = Property(bool, lambda self: False, notify=backdropRevisionChanged)
    backdropUvRect = Property(
        QVector4D, lambda self: QVector4D(0.0, 0.0, 1.0, 1.0), notify=backdropUvRectChanged
    )
    overApp = Property(bool, lambda self: False, notify=appearanceChanged)
    wallpaperShaderEnabled = Property(bool, lambda self: True, notify=appearanceChanged)
    bgBlur = Property(float, lambda self: 0.12, notify=appearanceChanged)
    edgeBlur = Property(float, lambda self: 0.215, notify=appearanceChanged)
    saturation = Property(float, lambda self: 1.40, notify=appearanceChanged)
    contrast = Property(float, lambda self: 1.15, notify=appearanceChanged)
    glassGain = Property(float, lambda self: 0.65, notify=appearanceChanged)
    wallpaperRadiusPx = Property(float, lambda self: 25.0, notify=appearanceChanged)
    compactRadiusPx = Property(float, lambda self: 15.0, notify=appearanceChanged)
    morphActive = Property(bool, lambda self: False, notify=morphChanged)

    @Slot(float, float, float, float)
    def setRestPrimaryRect(self, x: float, y: float, w: float, h: float) -> None:  # noqa: N802
        pass

    @Slot("QVariantList")
    def updateInputRects(self, rects: list[Any]) -> None:  # noqa: N802
        pass

    @Slot(bool)
    def setCompactMode(self, compact: bool) -> None:  # noqa: N802
        pass

    @Slot(bool)
    def setHovered(self, hovered: bool) -> None:  # noqa: N802
        pass

    @Slot("QVariantMap")
    def syncCompositorGlass(self, state: dict[str, Any]) -> None:  # noqa: N802
        self.synced_states.append(dict(state))


def test_kwin_plugin_binary_built_and_linked() -> None:
    so_path = PROJECT_ROOT / "kwin_plugin" / "build" / "bin" / "kwin" / "effects" / "plugins" / "shapeless_glass.so"
    assert so_path.is_file(), f"Missing built KWin plugin at {so_path}"

    ldd_res = subprocess.run(["ldd", "-r", str(so_path)], capture_output=True, text=True, check=False)
    combined = (ldd_res.stdout + "\n" + ldd_res.stderr).lower()
    assert "undefined symbol" not in combined, combined
    assert "not found" not in combined, combined

    raw = so_path.read_bytes()
    assert b"org.kde.kwin.EffectPluginFactory" in raw
    assert b"org.kde.kwin.ShapelessGlass" in raw
    assert b"Shapeless Liquid Glass" in raw
    assert b"pluginReady" in raw

    meta = json.loads((PROJECT_ROOT / "kwin_plugin" / "metadata.json").read_text(encoding="utf-8"))
    assert "Id" not in meta.get("KPlugin", {}), "KPlugin.Id should be omitted to avoid KWin metadata warnings"
    assert meta.get("KPlugin", {}).get("Version") == "1.1.0"
    assert b"1.1.0" in raw

    cpp_src = (PROJECT_ROOT / "kwin_plugin" / "src" / "shapeless_glass_effect.cpp").read_text(encoding="utf-8")
    assert "viewport.mapToRenderTarget(" in cpp_src
    assert "viewport.mapFromDeviceCoordinatesContained(" in cpp_src
    assert "EffectsHandler::viewRemoved" in cpp_src
    assert "EffectWindow::windowFrameGeometryChanged" in cpp_src
    assert "runProgressiveBlur(" in cpp_src
    assert "GL_RGBA16F" in cpp_src
    assert "fbos.captureValid" in cpp_src
    assert "u_styleMode" in cpp_src
    assert "u_neuroIntensity" in cpp_src
    assert "deviceRegion.translated(-viewport.renderOffset())" not in cpp_src

    hub_qml = (AppPaths.SRC_DIR / "widgets" / "w09_settings_hub" / "SettingsHub.qml").read_text(encoding="utf-8")
    assert 'label: "Background Blur"' in hub_qml
    blur_idx = hub_qml.index('label: "Background Blur"')
    assert "step: 0.01" in hub_qml[blur_idx : blur_idx + 220]


def test_kwin_plugin_glsl_shaders_validate_core_and_gles() -> None:
    validator = shutil.which("glslangValidator")
    if not validator:
        pytest.skip("glslangValidator not installed")

    shaders_dir = PROJECT_ROOT / "kwin_plugin" / "shaders"
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        for base in ("kawase", "shapeless_glass"):
            for stage in ("vert", "frag"):
                src = (shaders_dir / f"{base}.{stage}").read_text(encoding="utf-8")
                # Desktop OpenGL 3.3 Core
                core_file = tmp_path / f"{base}_330.{stage}"
                core_file.write_text("#version 330 core\n" + src, encoding="utf-8")
                res_core = subprocess.run([validator, str(core_file)], capture_output=True, text=True, check=False)
                assert res_core.returncode == 0, f"330 core error in {base}.{stage}: {res_core.stdout}{res_core.stderr}"

                # OpenGL ES 3.0
                es_file = tmp_path / f"{base}_300es.{stage}"
                es_file.write_text("#version 300 es\nprecision highp float;\n" + src, encoding="utf-8")
                res_es = subprocess.run([validator, str(es_file)], capture_output=True, text=True, check=False)
                assert res_es.returncode == 0, f"300 es error in {base}.{stage}: {res_es.stdout}{res_es.stderr}"


def test_wayland_bridge_exports_surface_id_symbol() -> None:
    so_path = AppPaths.UI_DIR / "libsmart_wayland_bridge.so"
    assert so_path.is_file()
    nm_res = subprocess.run(["nm", "-D", str(so_path)], capture_output=True, text=True, check=True)
    assert "sw_get_wl_surface_id" in nm_res.stdout


def test_kwin_glass_client_headless_safe_and_deduplicates(qt_app: QGuiApplication) -> None:
    client = KWinGlassClient()
    assert client.refresh_availability(try_autoload=False) is False
    assert client.available is False
    assert client.get_status() == {}

    # Verify JSON payload serialization & deduplication without requiring a live KWin bus
    sent_messages: list[tuple[str, str]] = []

    class _FakeBus:
        def isConnected(self) -> bool:  # noqa: N802
            return True

        def send(self, msg: Any) -> bool:
            args = msg.arguments()
            sent_messages.append((str(args[0]), str(args[1])))
            return True

    import PySide6.QtDBus as qtdbus

    orig_session_bus = qtdbus.QDBusConnection.sessionBus
    qtdbus.QDBusConnection.sessionBus = staticmethod(lambda: _FakeBus())  # type: ignore[assignment]
    try:
        client._set_available(True, "1.0.0")
        kwargs = dict(
            widget_id="06_music_player",
            pid=1234,
            surface_id=77,
            match_hint="shapeless-widget:06_music_player",
            enabled=True,
            opacity=0.95,
            corner_radius=25.0,
            mitosis_k=12.5,
            shadow_pad=24.0,
            bg_blur=0.12,
            edge_blur=0.215,
            saturation=1.40,
            contrast=1.15,
            gain=0.65,
            light_power=3.0,
            rect1=(24.0, 24.0, 520.0, 240.0),
            rect2=(0.0, 0.0, 0.0, 0.0),
            rect3=(0.0, 0.0, 0.0, 0.0),
            tint_rgba=(0.4, 0.2, 0.1, 0.35),
        )
        assert client.push_window_glass(**kwargs) is True
        # Second identical push must deduplicate (0 extra D-Bus sends)
        assert client.push_window_glass(**kwargs) is True
        assert len(sent_messages) == 1

        wid, payload_str = sent_messages[0]
        assert wid == "06_music_player"
        parsed = json.loads(payload_str)
        assert parsed["pid"] == 1234
        assert parsed["surface_id"] == 77
        assert parsed["rect1"] == [24.0, 24.0, 520.0, 240.0]
        assert parsed["tint_rgba"] == [0.4, 0.2, 0.1, 0.35]

        # Changing any uniform sends a new update
        kwargs["opacity"] = 0.5
        assert client.push_window_glass(**kwargs) is True
        assert len(sent_messages) == 2

        # Live plugin reload clears dedup cache and emits pluginReloaded
        reloaded: list[bool] = []
        client.pluginReloaded.connect(lambda: reloaded.append(True))
        client.onPluginReady("1.0.0")
        assert reloaded == [True]
        assert client.push_window_glass(**kwargs) is True
        assert len(sent_messages) == 3
    finally:
        qtdbus.QDBusConnection.sessionBus = orig_session_bus  # type: ignore[assignment]


def test_refractive_panel_passthrough_toggle_and_pure_ascii(qt_app: QGuiApplication) -> None:
    for qml_path in (
        AppPaths.UI_DIR / "RefractivePanel.qml",
        AppPaths.SRC_DIR / "widgets" / "w09_settings_hub" / "SettingsHub.qml",
    ):
        text = qml_path.read_text(encoding="utf-8")
        non_ascii = [ch for ch in text if ord(ch) > 127]
        assert not non_ascii, f"Non-ASCII characters found in {qml_path}: {non_ascii[:5]}"

    engine = QQmlEngine()
    host = _FakeWidgetHost(compositor_active=False)
    engine.rootContext().setContextProperty("WidgetHost", host)
    engine.rootContext().setContextProperty("WidgetId", "test_glass_panel")

    comp = QQmlComponent(engine, QUrl.fromLocalFile(str(AppPaths.UI_DIR / "RefractivePanel.qml")))
    assert comp.status() == QQmlComponent.Status.Ready, comp.errorString()
    obj = comp.create()
    assert obj is not None
    obj.setProperty("width", 520)
    obj.setProperty("height", 240)

    # Client-side fallback active when compositorGlassActive == False
    assert obj.property("compositorGlassActive") is False
    assert len(host.synced_states) == 0

    # Flip to KWin native compositor pass-through -> pushes uniforms immediately & disables client shader
    host.set_compositor_active(True)
    assert obj.property("compositorGlassActive") is True
    assert len(host.synced_states) >= 1
    latest = host.synced_states[-1]
    assert latest["rect1"] == [0.0, 0.0, 520.0, 240.0]
    assert pytest.approx(latest["cornerRadius"], abs=0.1) == 25.0
    assert pytest.approx(latest["bgBlur"], abs=1e-3) == 0.12

    # Updating cornerRadius or glassTint pushes updated state live
    prev_count = len(host.synced_states)
    obj.setProperty("cornerRadius", 18.0)
    assert len(host.synced_states) > prev_count
    assert pytest.approx(host.synced_states[-1]["cornerRadius"], abs=0.1) == 18.0

    # Disabling compositor glass returns smoothly to client-side mode
    host.set_compositor_active(False)
    assert obj.property("compositorGlassActive") is False
    obj.deleteLater()


def test_layer_shell_window_compositor_handoff_and_fullscreen_exclusion(qt_app: QGuiApplication) -> None:
    tokens = ThemeTokens()
    spy = _RecordingGlassClient(available=True)

    qml_entry = AppPaths.SRC_DIR / "widgets" / "w01_clock_pomodoro" / "ClockWidget.qml"
    win = LayerShellWindow(
        widget_id="01_clock_pomodoro",
        anchor="top_center",
        qml_entry=qml_entry,
        surface_size=(520, 220),
        theme_tokens=tokens,
        shadow_pad=0,
    )
    assert win.title() == "shapeless-widget:01_clock_pomodoro"
    win.set_kwin_glass_client(spy)
    win.set_compositor_glass_enabled(True)
    assert win.compositorGlassActive is True
    # Hidden window must not register active glass (removes instead)
    assert "01_clock_pomodoro" in spy.removed

    win.show()
    qt_app.processEvents()
    assert len(spy.pushed) >= 1
    assert spy.pushed[-1]["widget_id"] == "01_clock_pomodoro"
    assert spy.pushed[-1]["match_hint"] == "shapeless-widget:01_clock_pomodoro"
    assert spy.pushed[-1]["enabled"] is True

    # Fade opacity updates propagate straight to KWin
    win._set_visual_opacity(0.42)
    assert pytest.approx(spy.pushed[-1]["opacity"], abs=1e-3) == 0.42

    # Hiding removes from KWin immediately
    win.hide()
    qt_app.processEvents()
    assert spy.removed[-1] == "01_clock_pomodoro"
    win.close()

    # Fullscreen overlay must NEVER activate compositor glass
    fs_qml = AppPaths.SRC_DIR / "widgets" / "w06_music_player" / "MusicFullscreenView.qml"
    fs_win = LayerShellWindow(
        widget_id="06_music_player_fullscreen",
        anchor="fullscreen_overlay",
        qml_entry=fs_qml,
        surface_size=(1280, 720),
        theme_tokens=tokens,
        shadow_pad=0,
    )
    fs_win.set_kwin_glass_client(spy)
    fs_win.set_compositor_glass_enabled(True)
    assert fs_win.compositorGlassActive is False
    fs_win.close()

