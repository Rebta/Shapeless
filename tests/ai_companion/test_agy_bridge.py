"""Unit tests for Widget 07 Antigravity CLI (`agy`) Pro Cloud Bridge (H-AI-5)."""
from __future__ import annotations

import asyncio
import os
import signal
import sys
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ai_companion.agy_bridge import (  # noqa: E402
    FAST_TOOL_NAME,
    MODEL_LABELS,
    PROJECT_TOOL_NAME,
    AgyBridge,
    AgyJobRecord,
)
from ai_companion.bus import (  # noqa: E402
    AgyCliConfig,
    AIBus,
    AIConfig,
    TelemetryUpdateEvent,
    ToolCallRequestedEvent,
    ToolResultReadyEvent,
)


class FakeSubprocess:
    """Deterministic fake `asyncio.subprocess.Process` for bridge unit tests."""

    def __init__(
        self,
        *,
        pid: int = 41000,
        stdout: bytes = b"",
        stderr: bytes = b"",
        returncode: int = 0,
        delay_s: float = 0.0,
        ignore_sigterm: bool = False,
        gate: asyncio.Event | None = None,
        started_event: asyncio.Event | None = None,
    ) -> None:
        self.pid = pid
        self._stdout = stdout
        self._stderr = stderr
        self._target_rc = returncode
        self.returncode: int | None = None
        self._delay_s = delay_s
        self._ignore_sigterm = ignore_sigterm
        self._gate = gate
        self._started_event = started_event
        self._terminated_event = asyncio.Event()
        self.signals_received: list[int] = []

    def receive_signal(self, sig: int) -> None:
        self.signals_received.append(sig)
        if sig == signal.SIGKILL or (sig == signal.SIGTERM and not self._ignore_sigterm):
            self.returncode = -sig
            self._terminated_event.set()
            if self._gate is not None:
                self._gate.set()

    async def communicate(self) -> tuple[bytes, bytes]:
        if self._started_event is not None:
            self._started_event.set()
        if self._gate is not None:
            await self._gate.wait()
        elif self._delay_s > 0:
            await asyncio.sleep(self._delay_s)
        if self.returncode is None:
            self.returncode = self._target_rc
            self._terminated_event.set()
        return self._stdout, self._stderr

    async def wait(self) -> int:
        await self._terminated_event.wait()
        assert self.returncode is not None
        return self.returncode


class TestAgyBridge:
    @pytest.mark.asyncio
    async def test_ask_fast_brain_completion_and_no_shell_interpolation(self) -> None:
        bus = AIBus()
        telemetry_events: list[TelemetryUpdateEvent] = []
        result_events: list[ToolResultReadyEvent] = []
        bus.subscribe(TelemetryUpdateEvent, telemetry_events.append)
        bus.subscribe(ToolResultReadyEvent, result_events.append)

        captured_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

        async def fake_factory(*args: Any, **kwargs: Any) -> FakeSubprocess:
            captured_calls.append((args, kwargs))
            return FakeSubprocess(stdout=b"  42 is the answer.\n", returncode=0)

        bridge = AgyBridge(bus, AIConfig(), process_factory=fake_factory)
        await bridge.start()

        malicious_query = "What is 6*7? $(echo pwned); rm -rf /"
        req = ToolCallRequestedEvent(
            tool_name=FAST_TOOL_NAME,
            args={"query": malicious_query, "lang": "en"},
            turn_id="turn-fast-1",
            job_id="job-fast-1",
        )
        await bus.publish(req)

        # Let background task finish
        for _ in range(10):
            if result_events:
                break
            await asyncio.sleep(0.01)

        await bridge.stop()

        assert len(captured_calls) == 1
        argv, kwargs = captured_calls[0]
        assert list(argv) == [
            "agy",
            "--model",
            "gemini-4-hydrogen-low",
            "--output-format",
            "text",
            "--disable-slash-commands",
            "-p",
            malicious_query,
        ]
        assert kwargs["stdin"] == asyncio.subprocess.DEVNULL
        assert kwargs["stdout"] == asyncio.subprocess.PIPE
        assert kwargs["stderr"] == asyncio.subprocess.PIPE
        assert kwargs["start_new_session"] is True
        assert "shell" not in kwargs

        assert len(result_events) == 1
        res = result_events[0]
        assert res.job_id == "job-fast-1"
        assert res.tool_name == FAST_TOOL_NAME
        assert res.status == "ok"
        assert res.summary == "42 is the answer."
        assert res.artifact_md == ""
        assert res.turn_id == "turn-fast-1"

        assert len(telemetry_events) >= 2
        assert all(ev.source == "agy_bridge" for ev in telemetry_events)
        assert telemetry_events[0].cloud_jobs is not None
        assert telemetry_events[0].cloud_jobs[0]["status"] == "running"
        assert telemetry_events[-1].cloud_jobs is not None
        assert telemetry_events[-1].cloud_jobs[0]["status"] == "ok"
        assert telemetry_events[-1].cloud_jobs[0]["model_label"] == MODEL_LABELS[FAST_TOOL_NAME]

        rec = bridge.get_job("job-fast-1")
        assert isinstance(rec, AgyJobRecord)
        assert rec.status == "ok"
        assert rec.started_at is not None and rec.started_at > 0
        assert rec.elapsed_s >= 0.0

    @pytest.mark.asyncio
    async def test_delegate_project_completion_emits_artifact_md(self) -> None:
        bus = AIBus()
        result_events: list[ToolResultReadyEvent] = []
        bus.subscribe(ToolResultReadyEvent, result_events.append)

        captured_argv: list[str] = []
        markdown_output = (
            "# Event Bus Architecture\n\n"
            "Introduce typed frozen dataclasses for all eight topics.\n\n"
            "```python\n"
            "class AIBus:\n"
            "    pass\n"
            "```\n"
        )

        async def fake_factory(*args: Any, **kwargs: Any) -> FakeSubprocess:
            captured_argv.extend(str(a) for a in args)
            return FakeSubprocess(stdout=markdown_output.encode("utf-8"), returncode=0)

        bridge = AgyBridge(bus, AgyCliConfig(), process_factory=fake_factory)
        await bridge.start()

        req = ToolCallRequestedEvent(
            tool_name=PROJECT_TOOL_NAME,
            args={
                "goal": "Design the event bus",
                "workspace_path": "/tmp/my_repo",
                "deliverable_type": "architecture_plan",
            },
            turn_id="turn-proj-1",
            job_id="job-proj-1",
        )
        await bus.publish(req)

        for _ in range(10):
            if result_events:
                break
            await asyncio.sleep(0.01)

        await bridge.stop()

        assert captured_argv[:6] == [
            "agy",
            "--model",
            "gemini-4-neon-medium",
            "--output-format",
            "text",
            "--disable-slash-commands",
        ]
        assert "-p" in captured_argv
        assert "Design the event bus" in captured_argv[-1]

        assert len(result_events) == 1
        res = result_events[0]
        assert res.job_id == "job-proj-1"
        assert res.tool_name == PROJECT_TOOL_NAME
        assert res.status == "ok"
        assert res.artifact_md == markdown_output.strip()
        assert "Event Bus Architecture" in res.summary
        assert "```python" not in res.summary
        assert res.turn_id == "turn-proj-1"

        rec = bridge.get_job("job-proj-1")
        assert rec is not None
        assert rec.model_label == "Gemini 4 Neon"
        assert rec.artifact_md == markdown_output.strip()

    @pytest.mark.asyncio
    async def test_hard_timeout_triggers_killpg_sigterm_then_sigkill(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bus = AIBus()
        result_events: list[ToolResultReadyEvent] = []
        telemetry_events: list[TelemetryUpdateEvent] = []
        bus.subscribe(ToolResultReadyEvent, result_events.append)
        bus.subscribe(TelemetryUpdateEvent, telemetry_events.append)

        proc = FakeSubprocess(pid=55123, delay_s=5.0, ignore_sigterm=True)
        killpg_calls: list[tuple[int, int]] = []

        def fake_killpg(pgid: int, sig: int) -> None:
            killpg_calls.append((pgid, sig))
            proc.receive_signal(sig)

        monkeypatch.setattr(os, "getpgid", lambda pid: pid)
        monkeypatch.setattr(os, "killpg", fake_killpg)

        async def fake_factory(*_args: Any, **_kwargs: Any) -> FakeSubprocess:
            return proc

        cfg = AgyCliConfig(fast_timeout_s=0.05)
        bridge = AgyBridge(bus, cfg, process_factory=fake_factory, kill_grace_s=0.05)
        await bridge.start()

        await bus.publish(
            ToolCallRequestedEvent(
                tool_name=FAST_TOOL_NAME,
                args={"query": "hang forever", "lang": "en"},
                turn_id="turn-to",
                job_id="job-to",
            )
        )

        for _ in range(30):
            if result_events:
                break
            await asyncio.sleep(0.01)

        await bridge.stop()

        assert killpg_calls == [
            (55123, signal.SIGTERM),
            (55123, signal.SIGKILL),
        ]
        assert len(result_events) == 1
        assert result_events[0].status == "timeout"
        assert "timed out" in result_events[0].summary.lower()
        assert telemetry_events[-1].cloud_jobs is not None
        assert telemetry_events[-1].cloud_jobs[0]["status"] == "timeout"

    @pytest.mark.asyncio
    async def test_real_subprocess_timeout_kills_process_group(self) -> None:
        """Verify real OS subprocess + process group cleanup with zero mocks."""
        bus = AIBus()
        result_events: list[ToolResultReadyEvent] = []
        bus.subscribe(ToolResultReadyEvent, result_events.append)

        cfg = AgyCliConfig(
            binary=sys.executable,
            fast_args=["-c", "import time; time.sleep(30)"],
            fast_timeout_s=0.1,
        )
        bridge = AgyBridge(bus, cfg, kill_grace_s=0.2)
        await bridge.start()

        await bus.publish(
            ToolCallRequestedEvent(
                tool_name=FAST_TOOL_NAME,
                args={"query": "ignored", "lang": "en"},
                turn_id="turn-real-to",
                job_id="job-real-to",
            )
        )

        for _ in range(40):
            if result_events:
                break
            await asyncio.sleep(0.02)

        await bridge.stop()

        assert len(result_events) == 1
        assert result_events[0].status == "timeout"

    @pytest.mark.asyncio
    async def test_manual_cancel_job_mid_flight(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bus = AIBus()
        result_events: list[ToolResultReadyEvent] = []
        telemetry_events: list[TelemetryUpdateEvent] = []
        bus.subscribe(ToolResultReadyEvent, result_events.append)
        bus.subscribe(TelemetryUpdateEvent, telemetry_events.append)

        started = asyncio.Event()
        gate = asyncio.Event()
        proc = FakeSubprocess(pid=61234, gate=gate, started_event=started)
        killpg_calls: list[tuple[int, int]] = []

        def fake_killpg(pgid: int, sig: int) -> None:
            killpg_calls.append((pgid, sig))
            proc.receive_signal(sig)

        monkeypatch.setattr(os, "getpgid", lambda pid: pid)
        monkeypatch.setattr(os, "killpg", fake_killpg)

        async def fake_factory(*_args: Any, **_kwargs: Any) -> FakeSubprocess:
            return proc

        bridge = AgyBridge(bus, AgyCliConfig(), process_factory=fake_factory)
        await bridge.start()

        await bus.publish(
            ToolCallRequestedEvent(
                tool_name=PROJECT_TOOL_NAME,
                args={"goal": "Long task", "workspace_path": "/tmp", "deliverable_type": "code_diff"},
                turn_id="turn-cancel",
                job_id="job-cancel",
            )
        )
        await asyncio.wait_for(started.wait(), timeout=1.0)

        cancelled = await bridge.cancel_job("job-cancel")
        assert cancelled is True
        # Cancelling an already-terminated or unknown job returns False
        assert await bridge.cancel_job("job-cancel") is False
        assert await bridge.cancel_job("nonexistent") is False

        await bridge.stop()

        assert killpg_calls == [(61234, signal.SIGTERM)]
        assert len(result_events) == 1
        assert result_events[0].status == "cancelled"
        assert result_events[0].job_id == "job-cancel"
        assert telemetry_events[-1].cloud_jobs is not None
        assert telemetry_events[-1].cloud_jobs[0]["status"] == "cancelled"

    @pytest.mark.asyncio
    async def test_semaphore_caps_projects_at_two_and_queues_third(self) -> None:
        bus = AIBus()
        telemetry_events: list[TelemetryUpdateEvent] = []
        result_events: list[ToolResultReadyEvent] = []
        bus.subscribe(TelemetryUpdateEvent, telemetry_events.append)
        bus.subscribe(ToolResultReadyEvent, result_events.append)

        gates = {f"p{i}": asyncio.Event() for i in (1, 2, 3)}
        started = {f"p{i}": asyncio.Event() for i in (1, 2, 3)}
        spawned_order: list[str] = []

        async def fake_factory(*args: Any, **_kwargs: Any) -> FakeSubprocess:
            prompt = str(args[-1])
            for key in ("p1", "p2", "p3"):
                if key in prompt:
                    spawned_order.append(key)
                    return FakeSubprocess(
                        pid=70000 + int(key[1]),
                        stdout=f"Result for {key}".encode("utf-8"),
                        gate=gates[key],
                        started_event=started[key],
                    )
            # Fast brain call should bypass the project semaphore
            return FakeSubprocess(pid=70099, stdout=b"fast ok")

        bridge = AgyBridge(
            bus,
            AgyCliConfig(max_concurrent_projects=2),
            process_factory=fake_factory,
        )
        await bridge.start()

        for idx in (1, 2, 3):
            await bus.publish(
                ToolCallRequestedEvent(
                    tool_name=PROJECT_TOOL_NAME,
                    args={
                        "goal": f"task p{idx}",
                        "workspace_path": "/tmp",
                        "deliverable_type": "markdown_report",
                    },
                    turn_id=f"turn-{idx}",
                    job_id=f"job-p{idx}",
                )
            )

        await asyncio.wait_for(started["p1"].wait(), timeout=1.0)
        await asyncio.wait_for(started["p2"].wait(), timeout=1.0)
        await asyncio.sleep(0.02)

        # Only 2 projects may run concurrently; p3 must still be queued
        assert spawned_order == ["p1", "p2"]
        assert not started["p3"].is_set()
        snapshot = bridge.get_cloud_jobs_snapshot()
        statuses = {item["job_id"]: item["status"] for item in snapshot}
        assert statuses == {
            "job-p1": "running",
            "job-p2": "running",
            "job-p3": "queued",
        }
        assert any(
            ev.cloud_jobs is not None
            and any(j["job_id"] == "job-p3" and j["status"] == "queued" for j in ev.cloud_jobs)
            for ev in telemetry_events
        )

        # ask_fast_brain runs immediately even while both project slots are busy
        await bus.publish(
            ToolCallRequestedEvent(
                tool_name=FAST_TOOL_NAME,
                args={"query": "quick check", "lang": "en"},
                turn_id="turn-fast-concurrent",
                job_id="job-fast-concurrent",
            )
        )
        for _ in range(20):
            if any(r.job_id == "job-fast-concurrent" for r in result_events):
                break
            await asyncio.sleep(0.01)
        assert any(
            r.job_id == "job-fast-concurrent" and r.status == "ok" for r in result_events
        )

        # Release job 1 -> job 3 acquires the freed slot
        gates["p1"].set()
        await asyncio.wait_for(started["p3"].wait(), timeout=1.0)
        assert spawned_order == ["p1", "p2", "p3"]

        gates["p2"].set()
        gates["p3"].set()

        for _ in range(30):
            if len(result_events) == 4:
                break
            await asyncio.sleep(0.01)

        await bridge.stop()

        assert {r.job_id: r.status for r in result_events} == {
            "job-p1": "ok",
            "job-p2": "ok",
            "job-p3": "ok",
            "job-fast-concurrent": "ok",
        }

    @pytest.mark.asyncio
    async def test_missing_binary_and_nonzero_exit_emit_error_results(self) -> None:
        bus = AIBus()
        result_events: list[ToolResultReadyEvent] = []
        telemetry_events: list[TelemetryUpdateEvent] = []
        bus.subscribe(ToolResultReadyEvent, result_events.append)
        bus.subscribe(TelemetryUpdateEvent, telemetry_events.append)

        async def missing_factory(*_args: Any, **_kwargs: Any) -> FakeSubprocess:
            raise FileNotFoundError("No such file or directory: 'agy'")

        bridge_missing = AgyBridge(bus, AgyCliConfig(), process_factory=missing_factory)
        await bridge_missing.start()

        await bus.publish(
            ToolCallRequestedEvent(
                tool_name=FAST_TOOL_NAME,
                args={"query": "hello", "lang": "fr"},
                turn_id="turn-missing",
                job_id="job-missing",
            )
        )
        for _ in range(20):
            if result_events:
                break
            await asyncio.sleep(0.01)
        await bridge_missing.stop()

        assert len(result_events) == 1
        assert result_events[0].status == "error"
        assert "agy" in result_events[0].summary
        assert result_events[0].artifact_md == ""

        # Non-zero exit code
        result_events.clear()

        async def failing_factory(*_args: Any, **_kwargs: Any) -> FakeSubprocess:
            return FakeSubprocess(
                stdout=b"partial output",
                stderr=b"Error: Antigravity Pro auth session expired\n",
                returncode=2,
            )

        bridge_fail = AgyBridge(bus, AgyCliConfig(), process_factory=failing_factory)
        await bridge_fail.start()

        await bus.publish(
            ToolCallRequestedEvent(
                tool_name=PROJECT_TOOL_NAME,
                args={"goal": "build", "workspace_path": "/tmp", "deliverable_type": "code_diff"},
                turn_id="turn-fail",
                job_id="job-fail",
            )
        )
        for _ in range(20):
            if result_events:
                break
            await asyncio.sleep(0.01)
        await bridge_fail.stop()

        assert len(result_events) == 1
        assert result_events[0].status == "error"
        assert "code 2" in result_events[0].summary
        assert "auth session expired" in result_events[0].summary
        assert result_events[0].artifact_md == ""
        assert telemetry_events[-1].cloud_jobs[-1]["status"] == "error"

    @pytest.mark.asyncio
    async def test_stop_cleans_up_running_and_queued_jobs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bus = AIBus()
        result_events: list[ToolResultReadyEvent] = []
        bus.subscribe(ToolResultReadyEvent, result_events.append)

        procs: list[FakeSubprocess] = []
        started = [asyncio.Event(), asyncio.Event()]
        killpg_calls: list[tuple[int, int]] = []

        def fake_killpg(pgid: int, sig: int) -> None:
            killpg_calls.append((pgid, sig))
            for p in procs:
                if p.pid == pgid:
                    p.receive_signal(sig)

        monkeypatch.setattr(os, "getpgid", lambda pid: pid)
        monkeypatch.setattr(os, "killpg", fake_killpg)

        async def fake_factory(*_args: Any, **_kwargs: Any) -> FakeSubprocess:
            idx = len(procs)
            proc = FakeSubprocess(
                pid=81000 + idx,
                gate=asyncio.Event(),
                started_event=started[idx] if idx < 2 else None,
            )
            procs.append(proc)
            return proc

        bridge = AgyBridge(bus, AgyCliConfig(max_concurrent_projects=2), process_factory=fake_factory)
        await bridge.start()

        for idx in range(3):
            await bus.publish(
                ToolCallRequestedEvent(
                    tool_name=PROJECT_TOOL_NAME,
                    args={"goal": f"job {idx}", "workspace_path": "/tmp", "deliverable_type": "code_diff"},
                    turn_id=f"t-{idx}",
                    job_id=f"j-{idx}",
                )
            )

        await asyncio.wait_for(started[0].wait(), timeout=1.0)
        await asyncio.wait_for(started[1].wait(), timeout=1.0)

        await bridge.stop()

        # Only the 2 active processes were spawned and killed; the 3rd never spawned
        assert len(procs) == 2
        assert sorted(killpg_calls) == [
            (81000, signal.SIGTERM),
            (81001, signal.SIGTERM),
        ]
        assert {r.job_id: r.status for r in result_events} == {
            "j-0": "cancelled",
            "j-1": "cancelled",
            "j-2": "cancelled",
        }

        # After stop(), bridge is unsubscribed and ignores further requests
        count_before = len(result_events)
        await bus.publish(
            ToolCallRequestedEvent(
                tool_name=FAST_TOOL_NAME,
                args={"query": "after stop", "lang": "en"},
                turn_id="t-after",
                job_id="j-after",
            )
        )
        await asyncio.sleep(0.02)
        assert len(result_events) == count_before
