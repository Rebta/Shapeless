"""Integration tests for the end-to-end Integrated AI Features master toggle."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


def _make_daemon(tmp_path: Path, ai_section: dict[str, Any] | None = None) -> Any:
    from core.daemon.daemon import CoreDaemon
    from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault

    cfg_path = tmp_path / "config.json"
    daemon = CoreDaemon(socket_path=tmp_path / "daemon.sock", config_path=cfg_path)
    daemon.secrets_vault = SecretsVault(backend=InMemorySecretBackend())
    if ai_section is not None:
        daemon.config["ai_companion"] = dict(ai_section)
    return daemon


class _StubEmbedder:
    dim = 4

    def embed_query(self, _text: str) -> Any:
        import numpy as np

        return np.zeros(self.dim, dtype=np.float32)

    def embed_passage(self, _text: str) -> Any:
        import numpy as np

        return np.zeros(self.dim, dtype=np.float32)

    def embed_passages(self, texts: list[str]) -> Any:
        import numpy as np

        return np.zeros((len(texts), self.dim), dtype=np.float32)


class _StubTts:
    def configure(self, **_kwargs: Any) -> None:
        return None

    def resolve_voice(self, lang: str = "en") -> tuple[str, str, float]:
        return ("af_heart" if lang == "en" else "ff_siwis", "en-us", 1.0)


def test_config_normalization_and_backward_compatibility() -> None:
    from ai_companion.bus import AIConfig
    from widgets.w09_settings_hub.config_store import (
        build_default_config,
        is_ai_features_enabled,
        validate_and_normalize_config,
    )

    default_cfg = build_default_config()
    assert default_cfg["ai_companion"]["enabled"] is True
    assert is_ai_features_enabled(default_cfg) is True

    # Legacy ai_tier="none" without explicit enabled -> enabled=False, widget disabled
    legacy = validate_and_normalize_config({"ai_companion": {"ai_tier": "none"}})
    assert legacy["ai_companion"]["enabled"] is False
    assert legacy["ai_companion"]["ai_tier"] == "none"
    assert legacy["enabled_widgets"]["07_ai_assistant"] is False
    assert is_ai_features_enabled(legacy) is False

    # Explicit enabled=False preserves non-none ai_tier while disabling 07_ai_assistant
    disabled = validate_and_normalize_config(
        {
            "ai_companion": {"enabled": False, "ai_tier": "strong_hybrid"},
            "enabled_widgets": {"07_ai_assistant": True},
        }
    )
    assert disabled["ai_companion"]["enabled"] is False
    assert disabled["ai_companion"]["ai_tier"] == "strong_hybrid"
    assert disabled["enabled_widgets"]["07_ai_assistant"] is False

    # Explicit enabled=True with ai_tier="none" promotes tier to "light"
    promoted = validate_and_normalize_config(
        {"ai_companion": {"enabled": True, "ai_tier": "none"}}
    )
    assert promoted["ai_companion"]["enabled"] is True
    assert promoted["ai_companion"]["ai_tier"] == "light"
    assert is_ai_features_enabled(promoted) is True

    # AIConfig mirrors the same semantics
    assert AIConfig().is_enabled is True
    assert AIConfig.from_dict({"ai_tier": "none"}).enabled is False
    assert AIConfig.from_dict({"ai_tier": "none"}).is_enabled is False
    cfg_dis = AIConfig.from_dict({"enabled": False, "ai_tier": "strong_hybrid"})
    assert cfg_dis.ai_tier == "strong_hybrid"
    assert cfg_dis.is_enabled is False
    cfg_pro = AIConfig.from_dict({"enabled": True, "ai_tier": "none"})
    assert cfg_pro.ai_tier == "light"
    assert cfg_pro.is_enabled is True


@pytest.mark.asyncio
async def test_ai_service_zero_footprint_boot_when_disabled(tmp_path: Path) -> None:
    from PySide6.QtGui import QGuiApplication

    from ai_companion import AICompanionService

    QGuiApplication.instance() or QGuiApplication([])
    daemon = _make_daemon(tmp_path, {"enabled": False, "ai_tier": "strong_hybrid"})

    svc = AICompanionService(
        daemon,
        memory_brain_path=tmp_path / "brain",
        models_dir=tmp_path / "models",
        shm_cache_dir=tmp_path / "shm",
        embedder=_StubEmbedder(),  # type: ignore[arg-type]
        tts=_StubTts(),  # type: ignore[arg-type]
        stage_models=False,
        start_vram_poller=False,
        start_vault_watcher=False,
        start_dream_loop=False,
    )
    assert svc.ai_enabled is False
    assert svc.subsystems_running is False
    assert svc.llm_manager is None
    assert svc.voice_pipeline is None
    assert svc.memory_graph is None
    assert svc.agy_bridge is None
    assert svc.avatar_bridge.telemetry["status_label"] == "AI DISABLED"

    await svc.start()
    try:
        assert svc.subsystems_running is False
        assert svc.llm_manager is None
        assert svc.voice_pipeline is None
        assert svc.memory_graph is None
        assert svc.agy_bridge is None

        msg_res = await svc.handle_action("send_message", {"text": "hello"})
        assert msg_res == {"ok": False, "error": "ai_disabled"}
        voice_res = await svc.test_voice()
        assert voice_res == {"ok": False, "error": "ai_disabled"}
        assert svc.brain_stats()["disabled"] is True
        assert svc.subsystems_running is False
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_ai_service_live_toggle_off_on_off_via_ipc(tmp_path: Path) -> None:
    from PySide6.QtGui import QGuiApplication

    from ai_companion import AICompanionService

    QGuiApplication.instance() or QGuiApplication([])
    daemon = _make_daemon(tmp_path, {"enabled": True, "ai_tier": "light"})

    svc = AICompanionService(
        daemon,
        memory_brain_path=tmp_path / "brain",
        models_dir=tmp_path / "models",
        shm_cache_dir=tmp_path / "shm",
        embedder=_StubEmbedder(),  # type: ignore[arg-type]
        tts=_StubTts(),  # type: ignore[arg-type]
        vram_provider=lambda: (4096, 8192),
        meminfo_provider=lambda: 16.0,
        stage_models=False,
        start_vram_poller=False,
        start_vault_watcher=False,
        start_dream_loop=False,
    )
    await svc.start()
    try:
        assert svc.ai_enabled is True
        assert svc.subsystems_running is True
        assert svc.llm_manager is not None
        assert svc.memory_graph is not None
        assert svc.voice_pipeline is not None
        assert svc.agy_bridge is not None

        # Live toggle OFF via config_updated
        await daemon.ipc_bus.publish(
            "config_updated",
            {"config": {"ai_companion": {"enabled": False, "ai_tier": "light"}}},
        )
        assert svc.ai_enabled is False
        assert svc.subsystems_running is False
        assert svc.llm_manager is None
        assert svc.voice_pipeline is None
        assert svc.memory_graph is None
        assert svc.agy_bridge is None
        assert svc.avatar_bridge.telemetry["status_label"] == "AI DISABLED"

        # Live toggle ON via config_updated
        await daemon.ipc_bus.publish(
            "config_updated",
            {"config": {"ai_companion": {"enabled": True, "ai_tier": "light"}}},
        )
        assert svc.ai_enabled is True
        assert svc.subsystems_running is True
        assert svc.llm_manager is not None
        assert svc.voice_pipeline is not None
        assert svc.memory_graph is not None
        assert svc.agy_bridge is not None

        # Live toggle OFF again via handle_action
        res = await svc.handle_action("set_ai_enabled", {"enabled": False})
        assert res == {"ok": True, "enabled": False}
        assert svc.subsystems_running is False
        assert svc.llm_manager is None
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_agy_bridge_respects_ai_and_cloud_offload_flags() -> None:
    from ai_companion.agy_bridge import AgyBridge
    from ai_companion.bus import AIBus, AIConfig, ToolCallRequestedEvent, ToolResultReadyEvent

    spawned = 0

    async def _fail_if_called(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal spawned
        spawned += 1
        raise AssertionError("agy subprocess must not be spawned when disabled")

    # 1. cloud_offload_enabled=False
    bus1 = AIBus()
    results1: list[ToolResultReadyEvent] = []
    bus1.subscribe(ToolResultReadyEvent, lambda e: results1.append(e))
    bridge1 = AgyBridge(
        bus1,
        AIConfig(enabled=True, cloud_offload_enabled=False),
        process_factory=_fail_if_called,
    )
    await bridge1.start()
    try:
        assert await bridge1.run_dream_consolidation([{"role": "user", "content": "hi"}]) is None
        await bus1.publish(
            ToolCallRequestedEvent(tool_name="ask_fast_brain", args={"prompt": "test"}, turn_id="t1")
        )
        assert len(results1) == 1
        assert results1[0].status == "cancelled"
        assert "Cloud offload" in results1[0].summary
        assert spawned == 0
    finally:
        await bridge1.stop()

    # 2. enabled=False
    bus2 = AIBus()
    results2: list[ToolResultReadyEvent] = []
    bus2.subscribe(ToolResultReadyEvent, lambda e: results2.append(e))
    bridge2 = AgyBridge(
        bus2,
        AIConfig(enabled=False, cloud_offload_enabled=True),
        process_factory=_fail_if_called,
    )
    await bridge2.start()
    try:
        assert await bridge2.run_dream_consolidation([{"role": "user", "content": "hi"}]) is None
        await bus2.publish(
            ToolCallRequestedEvent(tool_name="ask_fast_brain", args={"prompt": "test"}, turn_id="t2")
        )
        assert len(results2) == 1
        assert results2[0].status == "cancelled"
        assert "Integrated AI" in results2[0].summary
        assert spawned == 0
    finally:
        await bridge2.stop()


@pytest.mark.asyncio
async def test_settings_hub_and_setup_wizard_ai_toggle(tmp_path: Path) -> None:
    from PySide6.QtGui import QGuiApplication

    from core.system.hardware_profiler import HardwareProfile
    from widgets.w00_setup_wizard.service import SetupWizardService
    from widgets.w09_settings_hub.service import SettingsHubService

    QGuiApplication.instance() or QGuiApplication([])
    daemon = _make_daemon(tmp_path)
    events: list[dict[str, Any]] = []
    daemon.ipc_bus.subscribe("config_updated", lambda _t, p: events.append(p))

    calls: list[str] = []

    class _FakeAiSvc:
        async def handle_action(self, action: str, _args: dict[str, Any]) -> dict[str, Any]:
            calls.append(action)
            return {"ok": True}

    daemon.services["07_ai_assistant"] = _FakeAiSvc()  # type: ignore[assignment]
    svc = SettingsHubService("09_settings_hub", daemon, enable_tray=False)
    await svc.start()
    try:
        assert svc.bridge.aiFeaturesEnabled is True
        svc.set_ai_features_enabled(False)
        await svc.flush_pending_saves()

        assert svc.bridge.aiFeaturesEnabled is False
        assert svc.config["enabled_widgets"]["07_ai_assistant"] is False
        assert svc.config["ai_companion"]["ai_tier"] == "strong_hybrid"  # preserved
        assert "Disabled" in svc.get_memory_brain_stats_text()
        assert svc.diagnostics["ai_features_enabled"] is False
        assert any(
            e.get("config", {}).get("ai_companion", {}).get("enabled") is False for e in events
        )
        persisted = json.loads(daemon.config_path.read_text(encoding="utf-8"))
        assert persisted["ai_companion"]["enabled"] is False
        assert persisted["enabled_widgets"]["07_ai_assistant"] is False

        # Cannot re-enable 07_ai_assistant widget directly while AI is disabled
        svc.set_widget_enabled("07_ai_assistant", True)
        assert svc.config["enabled_widgets"]["07_ai_assistant"] is False
        ai_entry = next(w for w in svc.get_widgets_list() if w["widget_id"] == "07_ai_assistant")
        assert ai_entry["ai_locked"] is True

        # Applying "dev" layout preset keeps 07_ai_assistant off while AI is disabled
        svc.apply_layout_preset("dev")
        assert svc.config["enabled_widgets"]["07_ai_assistant"] is False

        # Test voice is blocked while AI is disabled
        await svc.trigger_ai_test_voice()
        assert calls == []

        # Re-enabling restores widget and unlocks it
        svc.set_ai_features_enabled(True)
        await svc.flush_pending_saves()
        assert svc.bridge.aiFeaturesEnabled is True
        assert svc.config["enabled_widgets"]["07_ai_assistant"] is True
        assert svc.config["ai_companion"]["ai_tier"] == "strong_hybrid"
        ai_entry2 = next(w for w in svc.get_widgets_list() if w["widget_id"] == "07_ai_assistant")
        assert ai_entry2["ai_locked"] is False
    finally:
        await svc.stop()

    # SetupWizardService toggle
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
    wiz_cfg = tmp_path / "wiz_config.json"
    wiz = SetupWizardService(
        config_path=wiz_cfg,
        hardware_override=low_hw,
        packages_root=tmp_path / "pkgs",
        themes_root=tmp_path / "themes",
    )
    wiz.set_ai_features_enabled(False)
    assert wiz.bridge.aiFeaturesEnabled is False
    assert wiz.bridge.selectedAiTier == "none"
    assert wiz.config["enabled_widgets"]["07_ai_assistant"] is False

    wiz.set_ai_features_enabled(True)
    assert wiz.bridge.aiFeaturesEnabled is True
    assert wiz.bridge.selectedAiTier == "light"
    assert wiz.config["enabled_widgets"]["07_ai_assistant"] is True
