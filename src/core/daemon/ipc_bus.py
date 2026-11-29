"""Async NDJSON Unix Domain Socket IPC Bus + In-Process Pub/Sub & RPC Router."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from core.paths import AppPaths

logger = logging.getLogger(__name__)

TopicHandler = Callable[[str, dict[str, Any]], Awaitable[None] | None]
RpcHandler = Callable[[dict[str, Any]], Awaitable[Any] | Any]


class IpcBus:
    """Line-delimited JSON (NDJSON) Unix socket server & in-process event bus.

    Supports:
    - ``publish(topic, payload)`` -> delivers locally AND broadcasts to connected Unix socket clients.
    - ``subscribe(topic, handler)`` -> registers an async or sync callback (supports ``"*"`` wildcard).
    - ``register_rpc(target, method, handler)`` & ``call(target, method, params)`` -> request/response RPC.
    """

    def __init__(self, socket_path: Path | None = None) -> None:
        self.socket_path: Path = socket_path or AppPaths.runtime_socket_path()
        self._server: asyncio.AbstractServer | None = None
        self._clients: set[asyncio.StreamWriter] = set()
        self._subscribers: dict[str, list[TopicHandler]] = defaultdict(list)
        self._rpc_handlers: dict[tuple[str, str], RpcHandler] = {}
        self._running: bool = False

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self) -> None:
        if self._running:
            return
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        if self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except OSError:
                pass
        self._server = await asyncio.start_unix_server(
            self._handle_client, path=str(self.socket_path)
        )
        os.chmod(self.socket_path, 0o600)
        self._running = True
        logger.info("IPC bus listening on %s", self.socket_path)

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        for writer in list(self._clients):
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        self._clients.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if self.socket_path.exists():
            try:
                self.socket_path.unlink()
            except OSError:
                pass

    def subscribe(self, topic: str, handler: TopicHandler) -> Callable[[], None]:
        """Subscribe to a topic (or '*' for all topics). Returns an unsubscribe callable."""
        self._subscribers[topic].append(handler)

        def _unsubscribe() -> None:
            handlers = self._subscribers.get(topic)
            if handlers and handler in handlers:
                handlers.remove(handler)

        return _unsubscribe

    def register_rpc(self, target: str, method: str, handler: RpcHandler) -> None:
        self._rpc_handlers[(target, method)] = handler

    async def publish(self, topic: str, payload: dict[str, Any]) -> None:
        """Publish an event to in-process subscribers and all socket clients."""
        envelope = {"type": "event", "topic": topic, "payload": payload}
        await self._dispatch_local(topic, payload)
        await self._broadcast_socket(envelope)

    async def push_state_update(self, widget_id: str, payload: dict[str, Any]) -> None:
        """Convenience helper matching the documented NDJSON wire format."""
        envelope = {"type": "state_update", "widget_id": widget_id, "payload": payload}
        await self._dispatch_local(f"state_update:{widget_id}", payload)
        await self._dispatch_local("state_update", {"widget_id": widget_id, "payload": payload})
        await self._broadcast_socket(envelope)

    async def push_layout_cmd(
        self, widget_id: str, mode: str, reason: str = "", extra: dict[str, Any] | None = None
    ) -> None:
        cmd: dict[str, Any] = {"type": "layout_cmd", "widget_id": widget_id, "mode": mode, "reason": reason}
        if extra:
            cmd.update(extra)
        await self._dispatch_local("layout_cmd", cmd)
        await self._broadcast_socket(cmd)

    async def call(self, target: str, method: str, params: dict[str, Any] | None = None) -> Any:
        """Invoke a registered in-process RPC handler."""
        handler = self._rpc_handlers.get((target, method))
        if handler is None:
            raise KeyError(f"RPC handler not found: {target}.{method}")
        result = handler(params or {})
        if asyncio.iscoroutine(result) or isinstance(result, Awaitable):
            return await result
        return result

    async def _dispatch_local(self, topic: str, payload: dict[str, Any]) -> None:
        targets = list(self._subscribers.get(topic, ())) + list(self._subscribers.get("*", ()))
        for cb in targets:
            try:
                res = cb(topic, payload)
                if asyncio.iscoroutine(res) or isinstance(res, Awaitable):
                    await res
            except Exception:
                logger.exception("IPC subscriber error on topic '%s'", topic)

    async def _broadcast_socket(self, message: dict[str, Any]) -> None:
        if not self._clients:
            return
        raw = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        dead: list[asyncio.StreamWriter] = []
        for writer in list(self._clients):
            try:
                writer.write(raw)
                await writer.drain()
            except Exception:
                dead.append(writer)
        for writer in dead:
            self._clients.discard(writer)
            try:
                writer.close()
            except Exception:
                pass

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self._clients.add(writer)
        try:
            while not reader.at_eof():
                line = await reader.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError:
                    await self._send_line(writer, {"type": "error", "error": "invalid_json"})
                    continue

                msg_type = msg.get("type")
                if msg_type == "rpc":
                    req_id = msg.get("id") or str(uuid.uuid4())
                    target = str(msg.get("target", ""))
                    method = str(msg.get("method", ""))
                    params = msg.get("params") or {}
                    try:
                        result = await self.call(target, method, params)
                        await self._send_line(
                            writer, {"type": "rpc_result", "id": req_id, "ok": True, "result": result}
                        )
                    except Exception as exc:
                        await self._send_line(
                            writer, {"type": "rpc_result", "id": req_id, "ok": False, "error": str(exc)}
                        )
                elif msg_type == "publish":
                    topic = str(msg.get("topic", ""))
                    payload = msg.get("payload") or {}
                    await self.publish(topic, payload)
                elif msg_type == "action":
                    widget_id = str(msg.get("widget_id", ""))
                    action = str(msg.get("action", ""))
                    args = msg.get("args") or {}
                    await self._dispatch_local(
                        "action", {"widget_id": widget_id, "action": action, "args": args}
                    )
                else:
                    await self._send_line(
                        writer, {"type": "error", "error": f"unknown_type:{msg_type}"}
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.debug("IPC client disconnected unexpectedly", exc_info=True)
        finally:
            self._clients.discard(writer)
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

    @staticmethod
    async def _send_line(writer: asyncio.StreamWriter, payload: dict[str, Any]) -> None:
        raw = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        writer.write(raw)
        await writer.drain()


class IpcClient:
    """Lightweight async NDJSON client for external scripts or sub-processes."""

    def __init__(self, socket_path: Path | None = None) -> None:
        self.socket_path: Path = socket_path or AppPaths.runtime_socket_path()
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def connect(self) -> None:
        self._reader, self._writer = await asyncio.open_unix_connection(str(self.socket_path))

    async def close(self) -> None:
        if self._writer is not None:
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except Exception:
                pass
            self._writer = None
            self._reader = None

    async def send(self, msg: dict[str, Any]) -> None:
        if self._writer is None:
            raise RuntimeError("IpcClient is not connected")
        raw = (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")
        self._writer.write(raw)
        await self._writer.drain()

    async def recv(self, timeout: float = 2.0) -> dict[str, Any]:
        if self._reader is None:
            raise RuntimeError("IpcClient is not connected")
        line = await asyncio.wait_for(self._reader.readline(), timeout=timeout)
        if not line:
            raise EOFError("IPC server closed connection")
        return json.loads(line.decode("utf-8"))

    async def call_rpc(
        self, target: str, method: str, params: dict[str, Any] | None = None, timeout: float = 2.0
    ) -> Any:
        req_id = str(uuid.uuid4())
        await self.send(
            {"type": "rpc", "id": req_id, "target": target, "method": method, "params": params or {}}
        )
        while True:
            resp = await self.recv(timeout=timeout)
            if resp.get("type") == "rpc_result" and resp.get("id") == req_id:
                if not resp.get("ok"):
                    raise RuntimeError(resp.get("error", "RPC failed"))
                return resp.get("result")

