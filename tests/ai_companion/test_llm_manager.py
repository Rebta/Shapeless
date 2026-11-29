"""Unit and integration tests for Widget 07 Local LLM Manager."""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ai_companion.bus import (  # noqa: E402
    VALID_EMOTES,
    AIBus,
    AIConfig,
    LlmTokenChunkEvent,
    TelemetryUpdateEvent,
    ToolCallRequestedEvent,
    ToolResultReadyEvent,
    UserInputEvent,
    VadSpeechStartEvent,
)
from ai_companion.llm_manager import (  # noqa: E402
    LOCAL_ROUTER_TOOLS,
    MAX_SHM_CAP_BYTES,
    PEER_PERSONA_SYSTEM_PROMPT,
    LlamaServerProcess,
    LocalLLMManager,
    MockLLMEngine,
    ShmModelStager,
    _resolve_model_filename,
)

FORBIDDEN_PIN_FLAG = "--m" + "lock"


class _FakeProcess:
    def __init__(self) -> None:
        self.returncode: int | None = None
        self.terminated: bool = False
        self.killed: bool = False

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    async def wait(self) -> int:
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


class TestSchemasAndCliArgs:
    def test_local_router_tools_and_persona_prompt(self) -> None:
        assert len(LOCAL_ROUTER_TOOLS) == 3
        by_name = {entry["function"]["name"]: entry["function"] for entry in LOCAL_ROUTER_TOOLS}
        assert set(by_name.keys()) == {"search_memory", "ask_fast_brain", "delegate_project"}

        mem = by_name["search_memory"]["parameters"]
        assert mem["required"] == ["query"]
        assert "query" in mem["properties"]

        fast = by_name["ask_fast_brain"]["parameters"]
        assert fast["required"] == ["query", "lang"]
        assert {"query", "lang", "spoken_ack"}.issubset(set(fast["properties"].keys()))
        assert fast["properties"]["lang"]["enum"] == ["fr", "en", "mixed"]

        proj = by_name["delegate_project"]["parameters"]
        assert proj["required"] == ["goal", "workspace_path", "deliverable_type"]
        assert {"goal", "workspace_path", "deliverable_type", "spoken_ack"}.issubset(
            set(proj["properties"].keys())
        )
        assert proj["properties"]["deliverable_type"]["enum"] == [
            "code_diff",
            "markdown_report",
            "debug_analysis",
            "architecture_plan",
        ]

        assert "[emote:<id>]" in PEER_PERSONA_SYSTEM_PROMPT
        for emote in VALID_EMOTES:
            assert emote in PEER_PERSONA_SYSTEM_PROMPT

    def test_cli_args_live_and_dream_no_forbidden_pin_flag(self) -> None:
        live_args = LlamaServerProcess.build_live_args(
            model_path="/dev/shm/smart_ai_cache/model_3b.gguf",
            port=8081,
            slot_save_path="/dev/shm/smart_ai_cache/slots_3b",
        )
        assert live_args[0] == "llama-server"
        expected_live_pairs = [
            "--model",
            "/dev/shm/smart_ai_cache/model_3b.gguf",
            "--host",
            "127.0.0.1",
            "--port",
            "8081",
            "--n-gpu-layers",
            "99",
            "--ctx-size",
            "16384",
            "--flash-attn",
            "on",
            "--cache-type-k",
            "q8_0",
            "--cache-type-v",
            "q8_0",
            "--jinja",
            "--reasoning",
            "off",
            "--reasoning-budget",
            "0",
            "--parallel",
            "1",
            "--slot-save-path",
            "/dev/shm/smart_ai_cache/slots_3b",
            "--no-webui",
        ]
        assert live_args[1:] == expected_live_pairs
        assert FORBIDDEN_PIN_FLAG not in live_args

        cpu_args = LlamaServerProcess.build_cpu_live_args(
            model_path="/models/Qwen3.5-2B-Q4_K_M.gguf",
            port=8081,
            threads=4,
            ctx_size=8192,
        )
        assert cpu_args[:4] == ["nice", "-n", "15", "llama-server"]
        assert cpu_args[cpu_args.index("--n-gpu-layers") + 1] == "0"
        assert cpu_args[cpu_args.index("--threads") + 1] == "4"
        assert cpu_args[cpu_args.index("--ctx-size") + 1] == "8192"
        assert "--jinja" in cpu_args
        assert "--reasoning" in cpu_args
        assert FORBIDDEN_PIN_FLAG not in cpu_args

        dream_args = LlamaServerProcess.build_dream_args(
            model_path="/models/qwen2.5-14b.gguf",
            port=8082,
        )
        assert dream_args[:6] == ["nice", "-n", "19", "ionice", "-c", "3"]
        assert dream_args[6] == "llama-server"
        assert "--n-gpu-layers" in dream_args
        assert dream_args[dream_args.index("--n-gpu-layers") + 1] == "0"
        assert "--threads" in dream_args
        assert dream_args[dream_args.index("--threads") + 1] == "4"
        assert "--ctx-size" in dream_args
        assert dream_args[dream_args.index("--ctx-size") + 1] == "8192"
        assert "--no-mmap" not in dream_args
        assert "--mmap" not in dream_args
        assert "--parallel" in dream_args
        assert "--no-webui" in dream_args
        assert FORBIDDEN_PIN_FLAG not in dream_args

        llm_src = (SRC_DIR / "ai_companion" / "llm_manager.py").read_text(encoding="utf-8")
        assert FORBIDDEN_PIN_FLAG not in llm_src


class TestShmModelStager:
    def test_stages_within_cap_and_clamps_to_2_8_gb(self, tmp_path: Path) -> None:
        models_dir = tmp_path / "models"
        shm_dir = tmp_path / "shm"
        models_dir.mkdir()

        cfg = AIConfig(
            models_dir=str(models_dir),
            shm_cache_dir=str(shm_dir),
            shm_cap_bytes=10 * 1024**3,  # intentionally above 2.8 GB
            gaming_model_name="m15.gguf",
            desktop_model_name="m3.gguf",
        )
        stager = ShmModelStager(cfg)
        assert stager.cap_bytes == MAX_SHM_CAP_BYTES

        (models_dir / "m15.gguf").write_bytes(b"a" * 100)
        (models_dir / "m3.gguf").write_bytes(b"b" * 150)

        staged = stager.stage_models()
        assert staged["1.5B"] == shm_dir / "m15.gguf"
        assert staged["3B"] == shm_dir / "m3.gguf"
        assert stager.current_cache_bytes() == 250

    def test_enforces_cap_refuses_excess_and_cleans_stale(self, tmp_path: Path) -> None:
        models_dir = tmp_path / "models"
        shm_dir = tmp_path / "shm"
        models_dir.mkdir()
        shm_dir.mkdir()

        # Pre-existing stale & tmp files in shm_dir
        (shm_dir / "old_junk.gguf").write_bytes(b"x" * 180)
        (shm_dir / "m3.gguf.tmp").write_bytes(b"y" * 50)

        (models_dir / "m15.gguf").write_bytes(b"a" * 100)
        (models_dir / "m3.gguf").write_bytes(b"b" * 150)

        cfg = AIConfig(
            models_dir=str(models_dir),
            shm_cache_dir=str(shm_dir),
            shm_cap_bytes=200,
            gaming_model_name="m15.gguf",
            desktop_model_name="m3.gguf",
        )
        stager = ShmModelStager(cfg)
        staged = stager.stage_models()

        # Stale junk removed; 1.5B (100 B) fits; 3B (150 B) refused since 100+150 > 200
        assert staged["1.5B"] == shm_dir / "m15.gguf"
        assert staged["3B"] is None
        assert not (shm_dir / "old_junk.gguf").exists()
        assert not (shm_dir / "m3.gguf.tmp").exists()
        assert stager.current_cache_bytes() <= 200
        assert stager.last_refusal_reason is not None


class TestHotSwapStateMachine:
    @pytest.mark.asyncio
    async def test_immediate_downgrade_and_debounced_upgrade_with_slot_calls(
        self, tmp_path: Path
    ) -> None:
        slot_calls: list[tuple[str, str]] = []

        async def handle_slot(request: web.Request) -> web.Response:
            action = request.query.get("action", "")
            body = await request.json()
            slot_calls.append((action, body.get("filename", "")))
            return web.json_response({"ok": True})

        app = web.Application()
        app.router.add_post("/slots/0", handle_slot)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        live_port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        models_dir = tmp_path / "models"
        shm_dir = tmp_path / "shm"
        models_dir.mkdir()
        (models_dir / "g15.gguf").write_bytes(b"15")
        (models_dir / "d3.gguf").write_bytes(b"30")
        (models_dir / "dream14.gguf").write_bytes(b"14")
        fake_bin = tmp_path / "llama-server"
        fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

        spawned_cmds: list[list[str]] = []
        spawned_procs: list[_FakeProcess] = []

        async def fake_subproc(*args: Any, **_kwargs: Any) -> _FakeProcess:
            spawned_cmds.append([str(a) for a in args])
            proc = _FakeProcess()
            spawned_procs.append(proc)
            return proc

        bus = AIBus()
        telemetry_events: list[TelemetryUpdateEvent] = []
        bus.subscribe(TelemetryUpdateEvent, lambda ev: telemetry_events.append(ev))

        vram_state = {"free": 1500, "total": 4096}
        cfg = AIConfig(
            models_dir=str(models_dir),
            shm_cache_dir=str(shm_dir),
            gaming_model_name="g15.gguf",
            desktop_model_name="d3.gguf",
            dream_model_name="dream14.gguf",
            live_port=live_port,
        )
        manager = LocalLLMManager(
            bus,
            cfg,
            llama_binary=str(fake_bin),
            upgrade_debounce_s=0.08,
            vram_provider=lambda: (vram_state["free"], vram_state["total"]),
            meminfo_provider=lambda: 16.0,
            subprocess_factory=fake_subproc,
        )

        try:
            await manager.start()
            assert manager.state == "Desktop_3B"
            assert not manager.is_mock
            assert len(spawned_cmds) == 1
            assert "d3.gguf" in spawned_cmds[0][2]
            assert ("restore", "slot_3b.bin") in slot_calls

            # Hold gpu_model_lock briefly and verify swap waits for lock before proceeding
            await bus.gpu_model_lock.acquire()
            downgrade_task = asyncio.create_task(manager.on_fullscreen_changed(True))
            await asyncio.sleep(0.02)
            assert manager.state == "Desktop_3B"  # blocked on gpu_model_lock
            bus.gpu_model_lock.release()
            await downgrade_task

            assert manager.state == "Gaming_1_5B"
            assert spawned_procs[0].terminated is True
            assert ("save", "slot_3b.bin") in slot_calls
            assert ("restore", "slot_1.5b.bin") in slot_calls
            assert "g15.gguf" in spawned_cmds[1][2]

            # Exit fullscreen: must debounce before upgrading
            await manager.on_fullscreen_changed(False)
            assert manager.state == "Gaming_1_5B"
            await asyncio.sleep(0.02)
            assert manager.state == "Gaming_1_5B"

            # Alt-Tab back to fullscreen cancels upgrade debounce
            await manager.on_fullscreen_changed(True)
            await asyncio.sleep(0.10)
            assert manager.state == "Gaming_1_5B"

            # Exit fullscreen again with VRAM >= 1400 -> upgrades after 0.08s debounce
            await manager.on_fullscreen_changed(False)
            await asyncio.sleep(0.15)
            assert manager.state == "Desktop_3B"
            assert ("save", "slot_1.5b.bin") in slot_calls

            # Low VRAM < 1100 triggers immediate 0s downgrade even without fullscreen
            await manager.update_vram(950, 4096)
            assert manager.state == "Gaming_1_5B"

            # VRAM 1250 (< 1400) does NOT trigger upgrade
            await manager.update_vram(1250, 4096)
            await asyncio.sleep(0.12)
            assert manager.state == "Gaming_1_5B"

            # Telemetry reflects live model transitions
            active_models = [e.active_model for e in telemetry_events]
            assert "3B" in active_models
            assert "1.5B" in active_models
        finally:
            await manager.stop()
            await runner.cleanup()


class TestDreamPreemption:
    @pytest.mark.asyncio
    async def test_dream_aborts_under_10ms_on_vad_speech_start(self) -> None:
        request_started = asyncio.Event()

        async def slow_dream_handler(_request: web.Request) -> web.Response:
            request_started.set()
            await asyncio.sleep(5.0)
            return web.json_response(
                {"choices": [{"message": {"content": '{"episodic_summary": "late"}'}}]}
            )

        app = web.Application()
        app.router.add_post("/v1/chat/completions", slow_dream_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        dream_port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        bus = AIBus()
        telemetry: list[TelemetryUpdateEvent] = []
        bus.subscribe(TelemetryUpdateEvent, lambda ev: telemetry.append(ev))
        cfg = AIConfig(dream_port=dream_port)
        manager = LocalLLMManager(bus, cfg, meminfo_provider=lambda: 16.0)

        try:
            schema = {"type": "object", "properties": {"episodic_summary": {"type": "string"}}}
            dream_task = asyncio.create_task(
                manager.request_dream_completion(
                    [{"role": "user", "content": "summarize"}],
                    json_schema=schema,
                )
            )
            await asyncio.wait_for(request_started.wait(), timeout=1.0)

            t0 = time.perf_counter()
            await bus.publish(VadSpeechStartEvent())
            result = await dream_task
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            assert result is None
            assert elapsed_ms < 10.0, f"Dream abort took {elapsed_ms:.2f} ms (expected < 10 ms)"
            assert any(ev.dream_state == "aborted" for ev in telemetry)
        finally:
            await manager.stop()
            await runner.cleanup()

    @pytest.mark.asyncio
    async def test_dream_aborts_on_user_input_and_respects_ram_and_gaming_guards(self) -> None:
        request_started = asyncio.Event()

        async def slow_dream_handler(_request: web.Request) -> web.Response:
            request_started.set()
            await asyncio.sleep(5.0)
            return web.json_response({"choices": [{"message": {"content": "{}"}}]})

        app = web.Application()
        app.router.add_post("/v1/chat/completions", slow_dream_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        dream_port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        bus = AIBus()
        mem_gb = {"val": 14.5}
        manager = LocalLLMManager(
            bus,
            AIConfig(dream_port=dream_port),
            llama_binary="/nonexistent/llama-server",
            meminfo_provider=lambda: mem_gb["val"],
        )
        try:
            assert manager.can_run_dream() is True
            mem_gb["val"] = 10.0
            assert manager.can_run_dream() is False
            mem_gb["val"] = 14.5
            await manager.on_fullscreen_changed(True)
            assert manager.can_run_dream() is False
            await manager.on_fullscreen_changed(False)

            dream_task = asyncio.create_task(
                manager.request_dream_completion([{"role": "user", "content": "summarize"}])
            )
            await asyncio.wait_for(request_started.wait(), timeout=1.0)

            t0 = time.perf_counter()
            await bus.publish(UserInputEvent(text="Hey!", lang_hint="en"))
            result = await dream_task
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            assert result is None
            assert elapsed_ms < 10.0, f"Dream abort on UserInputEvent took {elapsed_ms:.2f} ms"
        finally:
            await manager.stop()
            await runner.cleanup()

    @pytest.mark.asyncio
    async def test_dream_completion_success_parses_json_schema(self) -> None:
        async def fast_dream_handler(_request: web.Request) -> web.Response:
            delta = {
                "upsert_nodes": [],
                "add_edges": [],
                "reinforce_ids": ["smart-widget-system"],
                "episodic_summary": "Consolidated session notes.",
            }
            return web.json_response(
                {"choices": [{"message": {"content": json.dumps(delta)}}]}
            )

        app = web.Application()
        app.router.add_post("/v1/chat/completions", fast_dream_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        dream_port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        bus = AIBus()
        manager = LocalLLMManager(bus, AIConfig(dream_port=dream_port))
        try:
            bus.clear_dream_abort()
            out = await manager.request_dream_completion(
                [{"role": "user", "content": "dream"}],
                json_schema={"type": "object"},
            )
            assert isinstance(out, dict)
            assert out["reinforce_ids"] == ["smart-widget-system"]
        finally:
            await manager.stop()
            await runner.cleanup()


class TestStreamingAndMockFallback:
    @pytest.mark.asyncio
    async def test_mock_engine_fallback_streaming_tools_and_tool_result(
        self, tmp_path: Path
    ) -> None:
        bus = AIBus()
        chunks: list[LlmTokenChunkEvent] = []
        tool_reqs: list[ToolCallRequestedEvent] = []
        telemetry: list[TelemetryUpdateEvent] = []

        bus.subscribe(LlmTokenChunkEvent, lambda ev: chunks.append(ev))
        bus.subscribe(ToolCallRequestedEvent, lambda ev: tool_reqs.append(ev))
        bus.subscribe(TelemetryUpdateEvent, lambda ev: telemetry.append(ev))

        cfg = AIConfig(
            models_dir=str(tmp_path / "missing_models"),
            shm_cache_dir=str(tmp_path / "shm"),
        )
        manager = LocalLLMManager(
            bus,
            cfg,
            llama_binary="/nonexistent/llama-server",
            memory_provider=lambda _ev: "[Memory] SmartWidgetSystem (0.94)",
        )

        try:
            await manager.start()
            assert manager.is_mock is True
            assert any(
                "MODEL_MISSING" in (ev.active_model or "") and "MOCK" in (ev.active_model or "")
                for ev in telemetry
            )

            # 1. Casual bilingual chat (auto FR detection without forced [fr] tags)
            ev1 = UserInputEvent(text="Salut, on regarde le shader ?", lang_hint="fr")
            await bus.publish(ev1)
            ev1_chunks = [c for c in chunks if c.turn_id == ev1.turn_id]
            assert ev1_chunks[-1].is_final is True
            full_reply1 = "".join(c.delta_text for c in ev1_chunks)
            assert full_reply1.startswith("[emote:")
            assert "Bien reçu" in full_reply1

            # 2. Fast brain tool trigger
            ev2 = UserInputEvent(text="Search what is the boiling point of nitrogen", lang_hint="en")
            await bus.publish(ev2)
            assert any(
                t.tool_name == "ask_fast_brain" and t.turn_id == ev2.turn_id for t in tool_reqs
            )

            # 3. Delegate project tool trigger
            ev3 = UserInputEvent(
                text="Delegate a refactor of the Wayland overlay", lang_hint="en"
            )
            await bus.publish(ev3)
            proj_reqs = [
                t for t in tool_reqs if t.tool_name == "delegate_project" and t.turn_id == ev3.turn_id
            ]
            assert len(proj_reqs) == 1
            assert proj_reqs[0].args["deliverable_type"] == "code_diff"

            # 4. ToolResultReadyEvent callback narration
            res_ev = ToolResultReadyEvent(
                job_id=proj_reqs[0].job_id,
                tool_name="delegate_project",
                summary="Refactored Wayland overlay cleanly.",
                status="ok",
                turn_id=ev3.turn_id,
            )
            before_count = len(chunks)
            await bus.publish(res_ev)
            narration_chunks = chunks[before_count:]
            assert narration_chunks[-1].is_final is True
            narration = "".join(c.delta_text for c in narration_chunks)
            assert "Refactored Wayland overlay cleanly." in narration
            assert narration.startswith("[emote:")
        finally:
            await manager.stop()

    @pytest.mark.asyncio
    async def test_live_sse_streaming_with_memory_injection_and_tool_call(
        self, tmp_path: Path
    ) -> None:
        captured_payloads: list[dict[str, Any]] = []

        async def sse_chat_handler(request: web.Request) -> web.StreamResponse:
            body = await request.json()
            captured_payloads.append(body)
            resp = web.StreamResponse(
                status=200,
                headers={"Content-Type": "text/event-stream"},
            )
            await resp.prepare(request)
            events = [
                {"choices": [{"delta": {"content": "[emote:thinking][en] Checking "}}]},
                {"choices": [{"delta": {"content": "that now."}}]},
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {
                                            "name": "ask_fast_brain",
                                            "arguments": '{"query": "KDE 6',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "function": {"arguments": ' protocols", "lang": "en"}'},
                                    }
                                ]
                            }
                        }
                    ]
                },
            ]
            for item in events:
                await resp.write(f"data: {json.dumps(item)}\n\n".encode("utf-8"))
            await resp.write(b"data: [DONE]\n\n")
            await resp.write_eof()
            return resp

        app = web.Application()
        app.router.add_post("/v1/chat/completions", sse_chat_handler)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        live_port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

        models_dir = tmp_path / "models"
        shm_dir = tmp_path / "shm"
        models_dir.mkdir()
        (models_dir / "g15.gguf").write_bytes(b"15")
        (models_dir / "d3.gguf").write_bytes(b"30")
        fake_bin = tmp_path / "llama-server"
        fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

        async def fake_subproc(*_args: Any, **_kwargs: Any) -> _FakeProcess:
            return _FakeProcess()

        bus = AIBus()
        chunks: list[LlmTokenChunkEvent] = []
        tool_reqs: list[ToolCallRequestedEvent] = []
        bus.subscribe(LlmTokenChunkEvent, lambda ev: chunks.append(ev))
        bus.subscribe(ToolCallRequestedEvent, lambda ev: tool_reqs.append(ev))

        cfg = AIConfig(
            models_dir=str(models_dir),
            shm_cache_dir=str(shm_dir),
            gaming_model_name="g15.gguf",
            desktop_model_name="d3.gguf",
            live_port=live_port,
        )

        async def mem_provider(ev: UserInputEvent) -> list[str]:
            return [f"- KDE Wayland note relevant to: {ev.text}"]

        manager = LocalLLMManager(
            bus,
            cfg,
            llama_binary=str(fake_bin),
            memory_provider=mem_provider,
            subprocess_factory=fake_subproc,
        )

        try:
            await manager.start()
            assert not manager.is_mock

            user_ev = UserInputEvent(text="How do KDE 6 protocols work?", lang_hint="en")
            await bus.publish(user_ev)

            assert len(captured_payloads) == 1
            sys_msg = captured_payloads[0]["messages"][0]["content"]
            assert "[MEMORY_CONTEXT]" in sys_msg
            assert "KDE Wayland note" in sys_msg
            assert captured_payloads[0]["tools"] == LOCAL_ROUTER_TOOLS

            assert "".join(c.delta_text for c in chunks) == "[emote:thinking][en] Checking that now."
            assert chunks[-1].is_final is True
            assert len(tool_reqs) == 1
            assert tool_reqs[0].tool_name == "ask_fast_brain"
            assert tool_reqs[0].args == {"query": "KDE 6 protocols", "lang": "en"}
        finally:
            await manager.stop()
            await runner.cleanup()


class TestGemma4AndGemma3ModelResolution:
    def test_prefers_gemma4_when_present_and_falls_back_to_qwen(self, tmp_path: Path) -> None:
        models_dir = tmp_path / "models"
        models_dir.mkdir()

        # Only Qwen present initially -> seamless Qwen fallback even with gemma4 default family
        (models_dir / "Qwen2.5-1.5B-Instruct-Q4_K_M.gguf").write_bytes(b"q15")
        (models_dir / "Qwen2.5-3B-Instruct-IQ3_M.gguf").write_bytes(b"q3")
        (models_dir / "Qwen2.5-14B-Instruct-Q4_K_M.gguf").write_bytes(b"q14")

        cfg_default = AIConfig(models_dir=str(models_dir))
        assert (
            _resolve_model_filename(
                models_dir, cfg_default.desktop_model_name, "3b", model_family=cfg_default.model_family, role="desktop"
            )
            == "Qwen2.5-3B-Instruct-IQ3_M.gguf"
        )

        # Download Gemma 3 -> picked over Qwen when Gemma 4 absent
        (models_dir / "gemma-3-4b-it-Q4_K_M.gguf").write_bytes(b"g34")
        assert (
            _resolve_model_filename(
                models_dir, cfg_default.desktop_model_name, "3b", model_family=cfg_default.model_family, role="desktop"
            )
            == "gemma-3-4b-it-Q4_K_M.gguf"
        )

        # Download Gemma 4 E2B / E4B / 12B -> Gemma 4 preferred
        (models_dir / "gemma-4-E2B-it-Q4_K_M.gguf").write_bytes(b"g42")
        (models_dir / "gemma-4-E4B-it-Q4_K_M.gguf").write_bytes(b"g44")
        (models_dir / "gemma-4-12B-it-Q4_K_M.gguf").write_bytes(b"g412")
        assert (
            _resolve_model_filename(
                models_dir, cfg_default.gaming_model_name, "1.5b", model_family="gemma4", role="gaming"
            )
            == "gemma-4-E2B-it-Q4_K_M.gguf"
        )
        assert (
            _resolve_model_filename(
                models_dir, cfg_default.desktop_model_name, "3b", model_family="gemma4", role="desktop"
            )
            == "gemma-4-E4B-it-Q4_K_M.gguf"
        )
        assert (
            _resolve_model_filename(
                models_dir, cfg_default.dream_model_name, "14b", model_family="gemma4", role="dream"
            )
            == "gemma-4-12B-it-Q4_K_M.gguf"
        )

        # Explicit gemma3 or qwen2.5 family overrides preference
        assert (
            _resolve_model_filename(
                models_dir, cfg_default.desktop_model_name, "3b", model_family="gemma3", role="desktop"
            )
            == "gemma-3-4b-it-Q4_K_M.gguf"
        )
        assert (
            _resolve_model_filename(
                models_dir, cfg_default.desktop_model_name, "3b", model_family="qwen2.5", role="desktop"
            )
            == "Qwen2.5-3B-Instruct-IQ3_M.gguf"
        )

    @pytest.mark.asyncio
    async def test_gemma4_active_label_in_manager(self, tmp_path: Path) -> None:
        models_dir = tmp_path / "models"
        models_dir.mkdir()
        (models_dir / "gemma-4-E2B-it-Q4_K_M.gguf").write_bytes(b"e2b")
        (models_dir / "gemma-4-E4B-it-Q4_K_M.gguf").write_bytes(b"e4b")
        fake_bin = tmp_path / "llama-server"
        fake_bin.write_text("#!/bin/sh\n", encoding="utf-8")

        async def fake_subproc(*_args: Any, **_kwargs: Any) -> _FakeProcess:
            return _FakeProcess()

        bus = AIBus()
        cfg = AIConfig(
            models_dir=str(models_dir),
            shm_cache_dir=str(tmp_path / "shm"),
            model_family="gemma4",
        )
        manager = LocalLLMManager(
            bus,
            cfg,
            llama_binary=str(fake_bin),
            vram_provider=lambda: (2600, 4096),
            subprocess_factory=fake_subproc,
        )
        await manager.start()
        try:
            assert manager.active_model_label == "Gemma 4 E4B"
            await manager.on_fullscreen_changed(True)
            assert manager.active_model_label == "Gemma 4 E2B"
        finally:
            await manager.stop()
