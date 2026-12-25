"""Antigravity CLI (`agy`) Pro Cloud Bridge for Widget 07 (H-AI-5)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import signal
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ai_companion.bus import (
    AIBus,
    AIConfig,
    AgyCliConfig,
    TelemetryUpdateEvent,
    ToolCallRequestedEvent,
    ToolResultReadyEvent,
)

logger = logging.getLogger(__name__)

FAST_TOOL_NAME = "ask_fast_brain"
PROJECT_TOOL_NAME = "delegate_project"

MODEL_LABELS: dict[str, str] = {
    FAST_TOOL_NAME: "Gemini 4 Hydrogen",
    PROJECT_TOOL_NAME: "Gemini 4 Neon",
}

TERMINAL_STATUSES: frozenset[str] = frozenset({"ok", "error", "timeout", "cancelled"})

_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)

ProcessFactory = Callable[..., Awaitable[Any]]


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Parse a JSON object from plain or Markdown-fenced cloud CLI output."""
    cleaned = _strip_ansi(raw_text).strip()
    if not cleaned:
        return None
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    m = _JSON_FENCE_RE.search(cleaned)
    if m:
        try:
            parsed = json.loads(m.group(1))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return None


@dataclass
class AgyJobRecord:
    """Mutable runtime tracking record for a single `agy` cloud job."""

    job_id: str
    tool_name: str
    model_label: str
    status: str = "queued"
    started_at: float | None = None
    elapsed_s: float = 0.0
    turn_id: str = ""
    summary: str = ""
    artifact_md: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable telemetry snapshot of this job."""
        data = asdict(self)
        data["elapsed_s"] = round(self.elapsed_s, 3)
        data["label"] = self.model_label
        return data


def _summarize_fast_output(stdout_text: str, max_chars: int = 2800) -> str:
    """Return a clean, full-fidelity answer block for `ask_fast_brain` (16K façade ctx)."""
    cleaned = _strip_ansi(stdout_text).strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    if not cleaned:
        return "Fast cloud lookup completed with no output."
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 3].rstrip() + "..."


def _summarize_project_output(
    stdout_text: str,
    deliverable_type: str = "",
    max_chars: int = 1000,
) -> str:
    """Extract a clean multi-sentence summary from a `delegate_project` Markdown output."""
    clean_stdout = _strip_ansi(stdout_text)
    lines: list[str] = []
    in_code_fence = False
    for raw_line in clean_stdout.splitlines():
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence or not stripped:
            continue
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            if heading:
                lines.append(heading)
        elif stripped.startswith(("- ", "* ")):
            lines.append(stripped[2:].strip())
        else:
            lines.append(stripped)
        if sum(len(part) for part in lines) >= max_chars:
            break

    joined = " — ".join(lines) if len(lines) > 1 and lines[0].endswith(":") is False else " ".join(lines)
    joined = " ".join(joined.split())
    if not joined:
        label = deliverable_type or "project"
        return f"Cloud {label} task completed; artifact ready in drawer."
    if len(joined) <= max_chars:
        return joined
    return joined[: max_chars - 3].rstrip() + "..."


def _extract_error_snippet(stderr_text: str, stdout_text: str, max_chars: int = 240) -> str:
    """Pick the most informative concise error snippet from process stderr/stdout."""
    raw = _strip_ansi(stderr_text).strip() or _strip_ansi(stdout_text).strip()
    compact = " ".join(raw.split())
    if not compact:
        return "no error output"
    if len(compact) <= max_chars:
        return compact
    return compact[: max_chars - 3].rstrip() + "..."


class AgyBridge:
    """Async subprocess bridge routing Widget 07 cloud tool calls to the `agy` CLI."""

    def __init__(
        self,
        bus: AIBus,
        config: AIConfig | AgyCliConfig | None = None,
        *,
        process_factory: ProcessFactory | None = None,
        kill_grace_s: float = 2.0,
        max_history: int = 50,
    ) -> None:
        self._bus = bus
        self._ai_config: AIConfig | None = config if isinstance(config, AIConfig) else None
        if isinstance(config, AIConfig):
            self._cli_config = config.agy_cli
        elif isinstance(config, AgyCliConfig):
            self._cli_config = config
        elif config is None:
            self._cli_config = AgyCliConfig()
        else:
            raise TypeError(
                f"Expected AIConfig, AgyCliConfig, or None, got {type(config)!r}"
            )

        self._process_factory: ProcessFactory = (
            process_factory if process_factory is not None else asyncio.create_subprocess_exec
        )
        self._kill_grace_s = max(0.05, float(kill_grace_s))
        self._max_history = max(1, int(max_history))

        concurrency = max(1, int(self._cli_config.max_concurrent_projects))
        self._project_semaphore = asyncio.Semaphore(concurrency)

        self._jobs: dict[str, AgyJobRecord] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._active_procs: dict[str, Any] = {}
        self._cancelled_ids: set[str] = set()
        self._unsubscribe: Callable[[], None] | None = None
        self._stopped = False

    @property
    def config(self) -> AgyCliConfig:
        """Return the active `AgyCliConfig`."""
        return self._cli_config

    def apply_config(self, config: AIConfig | AgyCliConfig) -> None:
        """Update active AI/CLI config without restarting the bridge."""
        if isinstance(config, AIConfig):
            self._ai_config = config
            self._cli_config = config.agy_cli
        elif isinstance(config, AgyCliConfig):
            self._cli_config = config

    def _cloud_allowed(self) -> bool:
        if self._ai_config is None:
            return True
        return bool(self._ai_config.is_enabled and self._ai_config.cloud_offload_enabled)

    @property
    def jobs(self) -> dict[str, AgyJobRecord]:
        """Return a shallow copy of tracked `AgyJobRecord` objects keyed by `job_id`."""
        return dict(self._jobs)

    def get_job(self, job_id: str) -> AgyJobRecord | None:
        """Return a tracked `AgyJobRecord` by ID, or `None` if absent."""
        return self._jobs.get(job_id)

    def get_cloud_jobs_snapshot(self) -> list[dict[str, Any]]:
        """Return serialized job records for `TelemetryUpdateEvent.cloud_jobs`."""
        return [record.to_dict() for record in self._jobs.values()]

    async def start(self) -> None:
        """Subscribe to `ToolCallRequestedEvent` on the `AIBus`."""
        self._stopped = False
        if self._unsubscribe is None:
            self._unsubscribe = self._bus.subscribe(
                ToolCallRequestedEvent, self._on_tool_call_requested
            )

    async def stop(self) -> None:
        """Unsubscribe, cancel all pending/running jobs, and kill active process groups."""
        self._stopped = True
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

        tasks = list(self._tasks.values())
        for job_id, task in list(self._tasks.items()):
            self._cancelled_ids.add(job_id)
            if not task.done():
                task.cancel()

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        self._tasks.clear()
        self._active_procs.clear()

    async def cancel_job(self, job_id: str) -> bool:
        """Cancel a queued or running cloud job and terminate its process group."""
        record = self._jobs.get(job_id)
        if record is None or record.status in TERMINAL_STATUSES:
            return False

        self._cancelled_ids.add(job_id)
        task = self._tasks.get(job_id)
        if task is None or task.done():
            return False

        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return True

    def build_command(self, tool_name: str, args: Mapping[str, Any]) -> list[str]:
        """Build a safe argv list from `AgyCliConfig` without shell interpolation."""
        binary = self._cli_config.binary.strip()
        if not binary:
            raise ValueError("AgyCliConfig.binary must be a non-empty executable name")

        drop_add_dir = False
        if tool_name == FAST_TOOL_NAME:
            template = self._cli_config.fast_args
            query = str(args.get("query") or args.get("prompt") or "")
            lang = str(args.get("lang") or "mixed")
            replacements = {
                "prompt": query,
                "query": query,
                "lang": lang,
            }
        elif tool_name == PROJECT_TOOL_NAME:
            template = self._cli_config.project_args
            goal = str(args.get("goal") or args.get("prompt") or "")
            raw_ws = str(args.get("workspace_path") or args.get("workspace") or "").strip()
            workspace = raw_ws or "scratch"
            if workspace.lower() in ("", "scratch", "none", "default"):
                drop_add_dir = True
            else:
                expanded = Path(workspace).expanduser()
                if expanded.is_dir():
                    workspace = str(expanded)
                elif "--add-dir" in template:
                    drop_add_dir = True
            deliverable_type = str(args.get("deliverable_type") or "")
            prompt_text = (
                f"{goal}\n\n[deliverable_type: {deliverable_type}]"
                if deliverable_type
                else goal
            )
            replacements = {
                "prompt": prompt_text,
                "goal": goal,
                "workspace": workspace,
                "workspace_path": workspace,
                "deliverable_type": deliverable_type,
            }
        else:
            raise ValueError(f"Unsupported cloud tool: {tool_name!r}")

        argv = [binary]
        skip_next = False
        for idx, token in enumerate(template):
            if skip_next:
                skip_next = False
                continue
            if drop_add_dir and token == "--add-dir" and idx + 1 < len(template):
                skip_next = True
                continue
            rendered = _PLACEHOLDER_RE.sub(
                lambda match: replacements.get(match.group(1), match.group(0)),
                token,
            )
            argv.append(rendered)
        return argv

    async def run_dream_consolidation(
        self,
        messages: Sequence[Mapping[str, Any]],
        json_schema: Mapping[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any] | str | None:
        """Run background Memory Brain consolidation asynchronously via `agy -p` (0 VRAM/RAM)."""
        if self._stopped or self._bus.dream_abort_event.is_set() or not self._cloud_allowed():
            return None

        parts: list[str] = []
        for msg in messages:
            role = str(msg.get("role", "user")).upper()
            content = str(msg.get("content", "")).strip()
            if content:
                parts.append(f"[{role}]\n{content}")
        if json_schema is not None:
            parts.append(
                "[STRICT_OUTPUT_REQUIREMENT]\n"
                "Return ONLY a single valid JSON object matching this JSON schema "
                "(no markdown fences, no commentary):\n"
                + json.dumps(json_schema, ensure_ascii=False)
            )
        prompt = "\n\n".join(parts)
        binary = self._cli_config.binary.strip() or "agy"
        argv = [binary]
        for token in self._cli_config.dream_args:
            argv.append(
                _PLACEHOLDER_RE.sub(
                    lambda m: prompt if m.group(1) in ("prompt", "query") else m.group(0),
                    token,
                )
            )
        if json_schema is not None:
            # agy requires --output-format json (or stream-json) when --json-schema is set
            if "--output-format" in argv:
                fmt_idx = argv.index("--output-format")
                if fmt_idx + 1 < len(argv) and argv[fmt_idx + 1] == "text":
                    argv[fmt_idx + 1] = "json"
            else:
                argv.extend(["--output-format", "json"])
            if "--json-schema" not in argv:
                argv.extend(["--json-schema", json.dumps(json_schema, ensure_ascii=False)])

        eff_timeout = float(timeout_s if timeout_s is not None else self._cli_config.dream_timeout_s)
        await self._bus.publish(
            TelemetryUpdateEvent(source="agy_bridge", dream_state="dreaming (cloud)")
        )
        proc: Any = None
        try:
            proc = await self._process_factory(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            comm_task = asyncio.create_task(proc.communicate())
            abort_task = asyncio.create_task(self._bus.dream_abort_event.wait())
            try:
                done, _ = await asyncio.wait(
                    {comm_task, abort_task},
                    timeout=eff_timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if not done:
                    comm_task.cancel()
                    abort_task.cancel()
                    await self._terminate_process_group(proc)
                    await self._bus.publish(
                        TelemetryUpdateEvent(source="agy_bridge", dream_state="idle (cloud)")
                    )
                    return None
                if abort_task in done or self._bus.dream_abort_event.is_set():
                    comm_task.cancel()
                    await self._terminate_process_group(proc)
                    await self._bus.publish(
                        TelemetryUpdateEvent(source="agy_bridge", dream_state="aborted")
                    )
                    return None
                abort_task.cancel()
                stdout_bytes, stderr_bytes = await comm_task
            except asyncio.CancelledError:
                await self._terminate_process_group(proc)
                raise
        except FileNotFoundError:
            logger.warning("agy binary '%s' not found for cloud Dream consolidation", binary)
            await self._bus.publish(
                TelemetryUpdateEvent(source="agy_bridge", dream_state="offline")
            )
            return None
        except Exception:
            logger.exception("Cloud Dream consolidation via agy failed")
            await self._bus.publish(
                TelemetryUpdateEvent(source="agy_bridge", dream_state="error")
            )
            return None

        stdout_text = _strip_ansi((stdout_bytes or b"").decode("utf-8", errors="replace")).strip()
        stderr_text = _strip_ansi((stderr_bytes or b"").decode("utf-8", errors="replace")).strip()
        await self._bus.publish(
            TelemetryUpdateEvent(source="agy_bridge", dream_state="idle (cloud)")
        )
        if getattr(proc, "returncode", 1) != 0:
            logger.warning(
                "Cloud Dream agy exited %s: %s",
                getattr(proc, "returncode", "?"),
                _extract_error_snippet(stderr_text, stdout_text),
            )
            return None

        if json_schema is not None:
            parsed = _extract_json_object(stdout_text)
            if isinstance(parsed, dict):
                # Unwrap agy --output-format json envelope when present
                structured = parsed.get("structured_output")
                if isinstance(structured, dict):
                    return structured
                if isinstance(parsed.get("response"), str) and "status" in parsed:
                    inner = _extract_json_object(parsed["response"])
                    if isinstance(inner, dict):
                        return inner
                return parsed
        return stdout_text or None

    async def _publish_telemetry(self) -> None:
        """Emit live `TelemetryUpdateEvent` containing current cloud job statuses."""
        await self._bus.publish(
            TelemetryUpdateEvent(
                source="agy_bridge",
                cloud_jobs=self.get_cloud_jobs_snapshot(),
            )
        )

    def _prune_history(self) -> None:
        """Trim oldest terminal records when exceeding `_max_history`."""
        terminal_ids = [
            jid for jid, rec in self._jobs.items() if rec.status in TERMINAL_STATUSES
        ]
        excess = len(terminal_ids) - self._max_history
        if excess > 0:
            for jid in terminal_ids[:excess]:
                self._jobs.pop(jid, None)
                self._cancelled_ids.discard(jid)

    async def _terminate_process_group(self, proc: Any) -> None:
        """Send SIGTERM to process group, wait up to `kill_grace_s`, then SIGKILL."""
        if proc is None or getattr(proc, "returncode", None) is not None:
            return

        pid = getattr(proc, "pid", None)
        if pid is None:
            terminate = getattr(proc, "terminate", None)
            if callable(terminate):
                terminate()
            wait = getattr(proc, "wait", None)
            if callable(wait):
                try:
                    await asyncio.wait_for(wait(), timeout=self._kill_grace_s)
                except asyncio.TimeoutError:
                    kill = getattr(proc, "kill", None)
                    if callable(kill):
                        kill()
                    await asyncio.gather(wait(), return_exceptions=True)
            return

        try:
            pgid = os.getpgid(pid)
        except ProcessLookupError:
            # Mock processes or just-exited processes may not be in the OS table;
            # os.killpg handles ProcessLookupError if the group truly exited.
            pgid = pid

        try:
            os.killpg(pgid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except PermissionError:
            logger.warning("Permission denied sending SIGTERM to pgid=%s", pgid)

        try:
            await asyncio.wait_for(proc.wait(), timeout=self._kill_grace_s)
        except asyncio.TimeoutError:
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                return
            except PermissionError:
                logger.warning("Permission denied sending SIGKILL to pgid=%s", pgid)
            try:
                await asyncio.wait_for(proc.wait(), timeout=1.0)
            except (asyncio.TimeoutError, ProcessLookupError):
                pass

    async def _finalize_job(
        self,
        record: AgyJobRecord,
        *,
        status: str,
        summary: str,
        artifact_md: str = "",
        elapsed_s: float | None = None,
    ) -> None:
        """Update terminal job fields, publish telemetry, and emit `ToolResultReadyEvent`."""
        record.status = status
        record.summary = summary
        record.artifact_md = artifact_md
        if elapsed_s is not None:
            record.elapsed_s = elapsed_s

        self._prune_history()
        await self._publish_telemetry()
        await self._bus.publish(
            ToolResultReadyEvent(
                job_id=record.job_id,
                tool_name=record.tool_name,
                summary=record.summary,
                artifact_md=record.artifact_md,
                status=record.status,
                turn_id=record.turn_id,
            )
        )

    async def _on_tool_call_requested(self, event: ToolCallRequestedEvent) -> None:
        """Handle incoming `ToolCallRequestedEvent` by scheduling async execution."""
        if self._stopped or event.job_id in self._jobs:
            return

        if not self._cloud_allowed():
            reason = (
                "Integrated AI features are disabled."
                if (self._ai_config is not None and not self._ai_config.is_enabled)
                else "Cloud offload is disabled."
            )
            disabled_record = AgyJobRecord(
                job_id=event.job_id,
                tool_name=event.tool_name,
                model_label=MODEL_LABELS.get(event.tool_name, "cloud"),
                status="cancelled",
                turn_id=event.turn_id,
                summary=reason,
            )
            self._jobs[event.job_id] = disabled_record
            await self._finalize_job(
                disabled_record,
                status="cancelled",
                summary=reason,
                elapsed_s=0.0,
            )
            return

        if event.tool_name not in MODEL_LABELS:
            unknown_record = AgyJobRecord(
                job_id=event.job_id,
                tool_name=event.tool_name,
                model_label="unknown",
                status="error",
                turn_id=event.turn_id,
                summary=f"Unsupported cloud tool: {event.tool_name}",
            )
            self._jobs[event.job_id] = unknown_record
            await self._finalize_job(
                unknown_record,
                status="error",
                summary=unknown_record.summary,
            )
            return

        initial_status = "queued" if event.tool_name == PROJECT_TOOL_NAME else "running"
        started_at = time.time() if initial_status == "running" else None
        record = AgyJobRecord(
            job_id=event.job_id,
            tool_name=event.tool_name,
            model_label=MODEL_LABELS[event.tool_name],
            status=initial_status,
            started_at=started_at,
            turn_id=event.turn_id,
        )
        self._jobs[event.job_id] = record
        await self._publish_telemetry()

        if self._stopped or event.job_id in self._cancelled_ids:
            await self._finalize_job(
                record,
                status="cancelled",
                summary=f"{event.tool_name} job {event.job_id} was cancelled.",
                elapsed_s=0.0,
            )
            return

        task = asyncio.create_task(
            self._run_job(event, record),
            name=f"agy-job-{event.job_id}",
        )
        self._tasks[event.job_id] = task

    async def _run_job(self, event: ToolCallRequestedEvent, record: AgyJobRecord) -> None:
        """Run a cloud job, applying concurrency cap for `delegate_project`."""
        try:
            if event.tool_name == PROJECT_TOOL_NAME:
                async with self._project_semaphore:
                    if self._stopped or event.job_id in self._cancelled_ids:
                        await self._finalize_job(
                            record,
                            status="cancelled",
                            summary=f"{event.tool_name} job {event.job_id} was cancelled.",
                            elapsed_s=0.0,
                        )
                        return
                    record.status = "running"
                    record.started_at = time.time()
                    await self._publish_telemetry()
                    await self._execute_subprocess(event, record)
            else:
                await self._execute_subprocess(event, record)
        except asyncio.CancelledError:
            proc = self._active_procs.pop(event.job_id, None)
            if proc is not None:
                await self._terminate_process_group(proc)
            await self._finalize_job(
                record,
                status="cancelled",
                summary=f"{event.tool_name} job {event.job_id} was cancelled.",
                elapsed_s=record.elapsed_s,
            )
        finally:
            self._tasks.pop(event.job_id, None)
            self._active_procs.pop(event.job_id, None)

    async def _execute_subprocess(
        self,
        event: ToolCallRequestedEvent,
        record: AgyJobRecord,
    ) -> None:
        """Spawn the `agy` subprocess with strict isolation, timeout, and error handling."""
        args = event.args if isinstance(event.args, Mapping) else {}
        start_mono = time.monotonic()
        timeout_s = (
            float(self._cli_config.fast_timeout_s)
            if event.tool_name == FAST_TOOL_NAME
            else float(self._cli_config.project_timeout_s)
        )

        try:
            argv = self.build_command(event.tool_name, args)
            proc = await self._process_factory(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except FileNotFoundError:
            elapsed = time.monotonic() - start_mono
            await self._finalize_job(
                record,
                status="error",
                summary=(
                    f"Antigravity CLI binary '{self._cli_config.binary}' was not found; "
                    "cannot reach cloud models."
                ),
                elapsed_s=elapsed,
            )
            return
        except OSError as exc:
            elapsed = time.monotonic() - start_mono
            await self._finalize_job(
                record,
                status="error",
                summary=f"Failed to start Antigravity CLI '{self._cli_config.binary}': {exc}",
                elapsed_s=elapsed,
            )
            return
        except Exception as exc:
            elapsed = time.monotonic() - start_mono
            await self._finalize_job(
                record,
                status="error",
                summary=f"Failed to prepare cloud command for {event.tool_name}: {exc}",
                elapsed_s=elapsed,
            )
            return

        self._active_procs[event.job_id] = proc
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                proc.communicate(),
                timeout=timeout_s,
            )
        except asyncio.TimeoutError:
            elapsed = time.monotonic() - start_mono
            await self._terminate_process_group(proc)
            await self._finalize_job(
                record,
                status="timeout",
                summary=f"{event.tool_name} timed out after {timeout_s:.1f}s.",
                elapsed_s=elapsed,
            )
            return
        except asyncio.CancelledError:
            record.elapsed_s = time.monotonic() - start_mono
            await self._terminate_process_group(proc)
            raise
        finally:
            self._active_procs.pop(event.job_id, None)

        elapsed = time.monotonic() - start_mono
        stdout_text = (stdout_bytes or b"").decode("utf-8", errors="replace").strip()
        stderr_text = (stderr_bytes or b"").decode("utf-8", errors="replace").strip()

        if proc.returncode != 0:
            snippet = _extract_error_snippet(stderr_text, stdout_text)
            await self._finalize_job(
                record,
                status="error",
                summary=f"agy exited with code {proc.returncode}: {snippet}",
                elapsed_s=elapsed,
            )
            return

        if event.tool_name == PROJECT_TOOL_NAME:
            deliverable_type = str(args.get("deliverable_type") or "")
            summary = _summarize_project_output(stdout_text, deliverable_type)
            artifact_md = stdout_text
        else:
            summary = _summarize_fast_output(stdout_text)
            artifact_md = ""

        await self._finalize_job(
            record,
            status="ok",
            summary=summary,
            artifact_md=artifact_md,
            elapsed_s=elapsed,
        )


__all__ = [
    "AgyBridge",
    "AgyJobRecord",
    "FAST_TOOL_NAME",
    "MODEL_LABELS",
    "PROJECT_TOOL_NAME",
    "ProcessFactory",
]
