"""Unit tests for the Qwen 3.5 Façade Rework, 3-Tier VRAM/CPU Policy, and Cloud Dream."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from ai_companion.agy_bridge import AgyBridge, PROJECT_TOOL_NAME
from ai_companion.bus import (
    AIBus,
    AIConfig,
    AgyCliConfig,
    LlmTokenChunkEvent,
    ToolCallRequestedEvent,
    ToolResultReadyEvent,
    UserInputEvent,
)
from ai_companion.llm_manager import (
    CpuHeadroomMonitor,
    LocalLLMManager,
    _ThinkStripper,
)


class _FakeProc:
    def __init__(self, pid: int = 4242, stdout: bytes = b"", returncode: int = 0) -> None:
        self.pid = pid
        self.returncode: int | None = None
        self._stdout = stdout
        self._final_rc = returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        self.returncode = self._final_rc
        return self._stdout, b""

    def terminate(self) -> None:
        self.returncode = 0

    def kill(self) -> None:
        self.returncode = -9

    async def wait(self) -> int:
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


class TestThreeTierVramAndCpuGuard:
    @pytest.mark.asyncio
    async def test_desktop_to_light_game_to_heavy_cpu_to_pause_and_recovery(
        self, tmp_path: Path
    ) -> None:
        models_dir = tmp_path / "models"
        models_dir.mkdir()
        (models_dir / "Qwen3.5-4B-Q4_K_M.gguf").write_bytes(b"4b")
        (models_dir / "Qwen3.5-2B-Q4_K_M.gguf").write_bytes(b"2b")

        spawned_cmds: list[list[str]] = []

        async def fake_spawn(*args: Any, **_kwargs: Any) -> _FakeProc:
            spawned_cmds.append([str(a) for a in args])
            return _FakeProc()

        # Start with plenty of CPU headroom (35% overall, 12/16 threads free, 20 GB RAM)
        cpu_state = {"overall": 35.0, "per_cpu": [30.0] * 12 + [60.0] * 4, "ram": 20.0}

        def cpu_provider() -> tuple[float, list[float], float]:
            return cpu_state["overall"], cpu_state["per_cpu"], cpu_state["ram"]

        bus = AIBus()
        cfg = AIConfig(
            models_dir=str(models_dir),
            shm_cache_dir=str(tmp_path / "shm"),
            model_family="qwen3.5",
        )
        mgr = LocalLLMManager(
            bus,
            cfg,
            llama_binary="/usr/bin/true",
            upgrade_debounce_s=0.05,
            vram_provider=lambda: (3500, 4096),
            cpu_provider=cpu_provider,
            subprocess_factory=fake_spawn,
            binary_resolver=lambda b: b,
        )

        try:
            # 1. Boot on Desktop -> Qwen 3.5 4B GPU
            await mgr.start(stage_models=False)
            assert mgr.state == "Desktop_3B"
            assert mgr.active_model_label == "Qwen 3.5 4B"
            assert "Qwen3.5-4B-Q4_K_M.gguf" in spawned_cmds[-1][2]
            assert "--ctx-size" in spawned_cmds[-1]
            assert spawned_cmds[-1][spawned_cmds[-1].index("--ctx-size") + 1] == "16384"

            # 2. Light gaming (osu! ~950 MB other VRAM) -> Qwen 3.5 2B GPU
            await mgr.update_vram(2100, 4096, other_vram_mb=950)
            assert mgr.state == "Gaming_1_5B"
            assert mgr.active_model_label == "Qwen 3.5 2B (GPU)"
            assert "Qwen3.5-2B-Q4_K_M.gguf" in spawned_cmds[-1][2]

            # 3. Heavy gaming (PlanetSide 2 ~2800 MB other VRAM, CPU still safe) -> 0 VRAM CPU 2B
            await mgr.update_vram(600, 4096, other_vram_mb=2800)
            assert mgr.state == "HeavyGame_CPU"
            assert mgr.active_model_label == "Qwen 3.5 2B (CPU)"
            assert spawned_cmds[-1][spawned_cmds[-1].index("--n-gpu-layers") + 1] == "0"

            # 4. PlanetSide 2 spikes CPU to 88% (only 1 free thread) for 2 polls -> Paused_HeavyLoad
            cpu_state["overall"] = 88.0
            cpu_state["per_cpu"] = [90.0] * 15 + [20.0]
            await mgr.update_vram(600, 4096, other_vram_mb=2800)
            assert mgr.state == "HeavyGame_CPU"  # 1-sample hysteresis prevents flapping
            await mgr.update_vram(600, 4096, other_vram_mb=2800)
            assert mgr.state == "Paused_HeavyLoad"
            assert mgr.is_paused is True
            assert mgr.live_process is None  # 0 VRAM, 0% CPU

            # 5. User message while paused routes cleanly to cloud agy without waking GPU/CPU
            tool_reqs: list[ToolCallRequestedEvent] = []
            chunks: list[LlmTokenChunkEvent] = []
            bus.subscribe(ToolCallRequestedEvent, tool_reqs.append)
            bus.subscribe(LlmTokenChunkEvent, chunks.append)

            await bus.publish(UserInputEvent(text="Quelle est la capitale du Japon ?", turn_id="t-pause"))
            assert len(tool_reqs) == 1
            assert tool_reqs[0].tool_name == "ask_fast_brain"
            assert any("pause locale" in c.delta_text for c in chunks)

            # Cloud result arrives while still paused -> delivered directly in fresh bubble
            before = len(chunks)
            await bus.publish(
                ToolResultReadyEvent(
                    job_id="job-p1",
                    tool_name="ask_fast_brain",
                    summary="Tokyo est la capitale du Japon.",
                    status="ok",
                    turn_id="t-pause",
                )
            )
            reply_chunks = chunks[before:]
            assert any("Tokyo" in c.delta_text for c in reply_chunks)
            assert reply_chunks[0].turn_id != "t-pause"

            # 6. Heavy game exits -> debounced recovery back to Desktop Qwen 3.5 4B GPU
            cpu_state["overall"] = 25.0
            cpu_state["per_cpu"] = [20.0] * 16
            await mgr.update_vram(3500, 4096, other_vram_mb=400)
            await asyncio.sleep(0.12)
            assert mgr.state == "Desktop_3B"
            assert mgr.active_model_label == "Qwen 3.5 4B"
        finally:
            await mgr.stop()


class TestThinkStripperAndCloudDream:
    def test_think_stripper_removes_split_think_blocks(self) -> None:
        stripper = _ThinkStripper()
        pieces = ["<thi", "nk>secret internal ", "reasoning</th", "ink>[emote:joy] Salut !"]
        out = "".join(stripper.feed(p, is_final=False) for p in pieces)
        out += stripper.feed("", is_final=True)
        assert out == "[emote:joy] Salut !"

    def test_agy_build_command_drops_scratch_add_dir(self) -> None:
        bus = AIBus()
        bridge = AgyBridge(bus, AgyCliConfig())
        argv = bridge.build_command(
            PROJECT_TOOL_NAME,
            {"goal": "Analyze bug", "workspace_path": "scratch", "deliverable_type": "debug_analysis"},
        )
        assert "--add-dir" not in argv
        assert argv[-2] == "-p"
        assert "Analyze bug" in argv[-1]

    @pytest.mark.asyncio
    async def test_cloud_dream_consolidation_parses_fenced_json(self) -> None:
        bus = AIBus()
        sample_delta = {
            "upsert_nodes": [],
            "add_edges": [],
            "reinforce_ids": ["user-osu"],
            "episodic_summary": "User tuned Qwen 3.5 for osu! and PlanetSide 2.",
        }

        async def fake_factory(*_args: Any, **_kwargs: Any) -> _FakeProc:
            out = f"```json\n{json.dumps(sample_delta)}\n```".encode("utf-8")
            return _FakeProc(stdout=out, returncode=0)

        bridge = AgyBridge(bus, AgyCliConfig(), process_factory=fake_factory)
        result = await bridge.run_dream_consolidation(
            [{"role": "user", "content": "Consolidate turns"}],
            json_schema={"type": "object"},
        )
        assert result == sample_delta

    def test_cpu_headroom_monitor_thresholds(self) -> None:
        mon = CpuHeadroomMonitor(lambda: (32.0, [20.0] * 12 + [80.0] * 4, 22.0))
        st = mon.sample()
        assert st.has_safe_headroom is True
        assert st.is_overloaded is False
        assert st.free_threads == 12
        assert 2 <= st.recommended_threads <= 6

