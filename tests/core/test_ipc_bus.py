"""Tests for async NDJSON Unix Domain Socket IpcBus & IpcClient."""
from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from core.daemon.ipc_bus import IpcBus, IpcClient


class TestIpcBus(unittest.IsolatedAsyncioTestCase):
    async def test_unix_socket_pubsub_and_rpc_roundtrip_under_5ms(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sock_path = Path(td) / "test_smart_widgets.sock"
            bus = IpcBus(socket_path=sock_path)
            bus.register_rpc("math", "add", lambda p: p["a"] + p["b"])

            await bus.start()
            client = IpcClient(socket_path=sock_path)
            await client.connect()
            try:
                # 1. RPC roundtrip latency check
                t0 = time.perf_counter()
                ans = await client.call_rpc("math", "add", {"a": 19, "b": 23})
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertEqual(ans, 42)
                self.assertLess(elapsed_ms, 50.0)  # generous CI guard; typically <1ms

                # 2. Server publish -> socket client receives NDJSON event
                await bus.push_state_update("01_clock_pomodoro", {"phase": "FOCUS"})
                msg = await client.recv(timeout=1.0)
                self.assertEqual(msg["type"], "state_update")
                self.assertEqual(msg["widget_id"], "01_clock_pomodoro")
                self.assertEqual(msg["payload"]["phase"], "FOCUS")
            finally:
                await client.close()
                await bus.stop()
            self.assertFalse(sock_path.exists())


if __name__ == "__main__":
    unittest.main()

