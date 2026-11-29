"""Unit and integration tests for Widget 05 (Market Graphs & Portfolio)."""
from __future__ import annotations

import asyncio
import os
import re
import ssl
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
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
from core.daemon.secrets_vault import InMemorySecretBackend, SecretsVault
from core.daemon.theme_watcher import ThemeTokens
from core.daemon.wallpaper_provider import WallpaperProvider
from core.paths import AppPaths
from core.ui.LayerShellWindow import AppPathsContext
from widgets.w05_market_pepperstone import register_widget
from widgets.w05_market_pepperstone.ctrader_client import (
    PROTO_HEARTBEAT_EVENT,
    STABLE_TIMEFRAMES,
    VAULT_SERVICE,
    VOLATILE_TIMEFRAMES,
    Candle,
    CTraderClient,
    compute_heikin_ashi,
    decode_proto_message,
    get_timeframes_for_symbol,
)
from widgets.w05_market_pepperstone.service import (
    SPATIAL_TRIGGER_EXPANDED,
    SPATIAL_TRIGGER_W2,
    MarketWidgetService,
)
from widgets.w05_market_pepperstone.tradingview_client import (
    TradingViewClient,
    encode_tv_packet,
    encode_tv_raw,
    extract_candles_from_tv_message,
    parse_tv_packets,
    parse_yahoo_chart_payload,
    resolve_tradingview_symbol,
    resolve_yahoo_symbol,
)
from widgets.w05_market_pepperstone.tradingview_launcher import launch_tradingview


class _FakeStreamWriter:
    """In-memory async StreamWriter capturing framed Protobuf writes."""

    def __init__(self, reader: asyncio.StreamReader) -> None:
        self.frames: list[bytes] = []
        self.closed: bool = False
        self._reader = reader

    def write(self, data: bytes) -> None:
        if self.closed:
            raise ConnectionResetError("Simulated closed stream")
        self.frames.append(data)

    async def drain(self) -> None:
        if self.closed:
            raise ConnectionResetError("Simulated closed stream")

    def close(self) -> None:
        self.closed = True
        self._reader.feed_eof()

    async def wait_closed(self) -> None:
        return None


class TestWidget05Market(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QGuiApplication.instance() or QGuiApplication([])

    def _make_daemon(self, tmpdir: str) -> CoreDaemon:
        sock = Path(tmpdir) / "test.sock"
        cfg = Path(tmpdir) / "config.json"
        daemon = CoreDaemon(socket_path=sock, config_path=cfg)
        daemon.secrets_vault = SecretsVault(backend=InMemorySecretBackend())
        return daemon

    async def _populate_vault(self, vault: SecretsVault, expires_at: float | None = None) -> None:
        exp = expires_at if expires_at is not None else (time.time() + 3600.0)
        await vault.set_secret(VAULT_SERVICE, "client_id", "cid_123")
        await vault.set_secret(VAULT_SERVICE, "client_secret", "csec_456")
        await vault.set_secret(VAULT_SERVICE, "access_token", "acc_initial")
        await vault.set_secret(VAULT_SERVICE, "refresh_token", "ref_initial")
        await vault.set_secret(VAULT_SERVICE, "account_id", "998877")
        await vault.set_secret(VAULT_SERVICE, "token_expires_at", str(int(exp)))
        await vault.set_secret(VAULT_SERVICE, "environment", "demo")

    def test_heikin_ashi_math_and_adaptive_timeframes(self) -> None:
        bars = [
            Candle(timestamp=1000.0, open=100.0, high=110.0, low=95.0, close=105.0, volume=10.0),
            Candle(timestamp=2000.0, open=105.0, high=120.0, low=102.0, close=115.0, volume=12.0),
        ]
        ha = compute_heikin_ashi(bars)
        self.assertEqual(len(ha), 2)

        # Bar 0: HA_Close = (100+110+95+105)/4 = 102.5, HA_Open = (100+105)/2 = 102.5
        self.assertAlmostEqual(ha[0]["close"], 102.5)
        self.assertAlmostEqual(ha[0]["open"], 102.5)
        self.assertAlmostEqual(ha[0]["high"], 110.0)
        self.assertAlmostEqual(ha[0]["low"], 95.0)

        # Bar 1: HA_Close = (105+120+102+115)/4 = 110.5, HA_Open = (102.5+102.5)/2 = 102.5
        self.assertAlmostEqual(ha[1]["close"], 110.5)
        self.assertAlmostEqual(ha[1]["open"], 102.5)
        self.assertAlmostEqual(ha[1]["high"], 120.0)
        self.assertAlmostEqual(ha[1]["low"], 102.0)

        self.assertEqual(get_timeframes_for_symbol("XAUUSD"), VOLATILE_TIMEFRAMES)
        self.assertEqual(get_timeframes_for_symbol("EURUSD"), VOLATILE_TIMEFRAMES)
        self.assertEqual(get_timeframes_for_symbol("US100"), STABLE_TIMEFRAMES)
        self.assertEqual(get_timeframes_for_symbol("US500"), STABLE_TIMEFRAMES)

    def test_tradingview_protocol_and_yahoo_mapping_helpers(self) -> None:
        self.assertEqual(resolve_tradingview_symbol("XAUUSD"), "PEPPERSTONE:XAUUSD")
        self.assertEqual(resolve_tradingview_symbol("PEPPERSTONE:XAUUSD"), "PEPPERSTONE:XAUUSD")
        self.assertEqual(resolve_tradingview_symbol("AAPL"), "AAPL")
        self.assertEqual(resolve_yahoo_symbol("XAUUSD"), "GC=F")
        self.assertEqual(resolve_yahoo_symbol("EURUSD"), "EURUSD=X")
        self.assertEqual(resolve_yahoo_symbol("GBPUSD"), "GBPUSD=X")
        self.assertEqual(resolve_yahoo_symbol("BTCUSD"), "BTC-USD")
        self.assertEqual(resolve_yahoo_symbol("ETHUSD"), "ETH-USD")
        self.assertEqual(resolve_yahoo_symbol("US100"), "NQ=F")
        self.assertEqual(resolve_yahoo_symbol("US500"), "ES=F")
        self.assertEqual(resolve_yahoo_symbol("GER40"), "^GDAXI")
        self.assertEqual(resolve_yahoo_symbol("PEPPERSTONE:XAUUSD"), "GC=F")
        self.assertEqual(resolve_yahoo_symbol("NVDA"), "NVDA")

        # Packet framing & multi-packet parsing including heartbeat
        pkt1 = encode_tv_raw("~h~1")
        pkt2 = encode_tv_packet(
            "timescale_update",
            [
                "cs_test",
                {
                    "sds_1": {
                        "s": [
                            {"i": 0, "v": [1700000000, 2640.0, 2650.0, 2638.0, 2648.5, 120]},
                            {"i": 1, "v": [1700003600, 2648.5, 2655.0, 2646.0, 2652.0, 95]},
                        ]
                    }
                },
            ],
        )
        pkts = parse_tv_packets(pkt1 + pkt2)
        self.assertEqual(len(pkts), 2)
        self.assertEqual(pkts[0], "~h~1")
        import json

        parsed_bars = extract_candles_from_tv_message(json.loads(pkts[1]))
        self.assertEqual(len(parsed_bars), 2)
        self.assertAlmostEqual(parsed_bars[0].open, 2640.0)
        self.assertAlmostEqual(parsed_bars[1].close, 2652.0)

        # Yahoo Finance 2h aggregation from 60m bars
        yahoo_payload = {
            "chart": {
                "result": [
                    {
                        "meta": {"regularMarketPrice": 2655.0, "chartPreviousClose": 2640.0},
                        "timestamp": [0, 3600, 7200, 10800],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [2640.0, 2642.0, 2645.0, 2650.0],
                                    "high": [2645.0, 2648.0, 2652.0, 2657.0],
                                    "low": [2639.0, 2641.0, 2644.0, 2649.0],
                                    "close": [2642.0, 2645.0, 2650.0, 2655.0],
                                    "volume": [10, 20, 30, 40],
                                }
                            ]
                        },
                    }
                ]
            }
        }
        bars_2h, tick = parse_yahoo_chart_payload(yahoo_payload, timeframe="2h")
        self.assertEqual(len(bars_2h), 2)
        self.assertAlmostEqual(bars_2h[0].open, 2640.0)
        self.assertAlmostEqual(bars_2h[0].high, 2648.0)
        self.assertAlmostEqual(bars_2h[0].low, 2639.0)
        self.assertAlmostEqual(bars_2h[0].close, 2645.0)
        self.assertAlmostEqual(bars_2h[0].volume, 30.0)
        self.assertAlmostEqual(tick["bid"], 2655.0)

    async def test_defaults_to_tradingview_without_ctrader_credentials(self) -> None:
        async def fake_ws(symbol: str, timeframe: str, count: int) -> list[Candle]:
            base = 2650.0 if symbol == "XAUUSD" else 200.0
            return [
                Candle(
                    timestamp=1700000000.0 + idx * 3600.0,
                    open=base + idx,
                    high=base + idx + 2.0,
                    low=base + idx - 1.0,
                    close=base + idx + 1.0,
                    volume=50.0,
                )
                for idx in range(20)
            ]

        async def fake_scanner(symbols: Any) -> dict[str, dict[str, float]]:
            return {
                sym: {"bid": 2669.0, "ask": 2669.2, "change_pct": 0.72}
                for sym in symbols
            }

        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            tv_client = TradingViewClient(ws_fetch_fn=fake_ws, scanner_fetch_fn=fake_scanner)
            svc = MarketWidgetService(daemon, tv_client=tv_client, poll_interval_s=60.0)
            await svc.start()
            try:
                self.assertEqual(svc.active_provider, "tradingview")
                self.assertEqual(svc.bridge.dataSource, "tradingview")
                self.assertEqual(svc.bridge.connectionMode, "TRADINGVIEW")
                self.assertEqual(len(svc.bridge.candles), 20)
                self.assertGreater(len(svc.bridge.symbols), 0)
                self.assertEqual(svc.bridge.positions, [])
                self.assertAlmostEqual(svc.bridge.bidPrice, 2669.0)
            finally:
                await svc.stop()

    async def test_yahoo_fallback_and_connection_error_no_fake_curves(self) -> None:
        async def failing_ws(_symbol: str, _timeframe: str, _count: int) -> list[Candle]:
            raise ConnectionError("TradingView WS unreachable")

        async def working_yahoo(symbol: str, _timeframe: str) -> tuple[list[Candle], dict[str, float]]:
            bars = [
                Candle(
                    timestamp=1700000000.0 + i * 3600.0,
                    open=190.0 + i,
                    high=192.0 + i,
                    low=189.0 + i,
                    close=191.0 + i,
                    volume=100.0,
                )
                for i in range(12)
            ]
            return bars, {"bid": 202.0, "ask": 202.0, "change_pct": 1.25}

        async def failing_scanner(_symbols: Any) -> dict[str, dict[str, float]]:
            raise ConnectionError("Scanner blocked")

        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            tv_client = TradingViewClient(
                ws_fetch_fn=failing_ws,
                scanner_fetch_fn=failing_scanner,
                yahoo_fetch_fn=working_yahoo,
            )
            svc = MarketWidgetService(daemon, tv_client=tv_client, poll_interval_s=60.0)
            await svc.start()
            try:
                self.assertEqual(svc.bridge.connectionMode, "YAHOO_FALLBACK")
                self.assertEqual(len(svc.bridge.candles), 12)
                self.assertAlmostEqual(svc.bridge.bidPrice, 202.0)

                # Now simulate both primary and secondary failing -> ZERO fake curves!
                async def failing_yahoo(_s: str, _t: str) -> tuple[list[Candle], dict[str, float]]:
                    raise ConnectionError("Yahoo Finance offline")

                tv_client._yahoo_fetch_fn = failing_yahoo
                ok = await svc.refresh_now()
                self.assertFalse(ok)
                self.assertEqual(svc.bridge.connectionMode, "CONNECTION_ERROR")
                self.assertEqual(svc.bridge.candles, [])
                self.assertIn("TradingView WS unreachable", svc.bridge.statusMessage)
                self.assertIn("Yahoo Finance offline", svc.bridge.statusMessage)
            finally:
                await svc.stop()

    async def test_ctrader_selected_without_credentials_setup_required_no_fake_curves(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            daemon.config = {
                "market": {
                    "data_source": "ctrader",
                    "watchlist": ["XAUUSD", "EURUSD"],
                }
            }
            svc = MarketWidgetService(daemon, poll_interval_s=60.0)
            await svc.start()
            try:
                self.assertEqual(svc.active_provider, "ctrader")
                self.assertEqual(svc.client.mode, "SETUP_REQUIRED")
                self.assertFalse(svc.client.is_connected)
                self.assertEqual(svc.bridge.connectionMode, "SETUP_REQUIRED")
                self.assertEqual(svc.bridge.candles, [])
                self.assertEqual(svc.bridge.positions, [])
                self.assertEqual([s["symbol"] for s in svc.bridge.symbols], ["XAUUSD", "EURUSD"])
            finally:
                await svc.stop()

    async def test_configurable_watchlist_and_live_config_updated_reload(self) -> None:
        async def fake_ws(symbol: str, _timeframe: str, _count: int) -> list[Candle]:
            return [
                Candle(timestamp=1700000000.0, open=100.0, high=102.0, low=99.0, close=101.0, volume=10.0)
            ]

        async def fake_scanner(symbols: Any) -> dict[str, dict[str, float]]:
            return {sym: {"bid": 123.45, "ask": 123.45, "change_pct": 0.5} for sym in symbols}

        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            daemon.config = {
                "market": {
                    "data_source": "tradingview",
                    "watchlist": ["NVDA", "ETHUSD", "PEPPERSTONE:XAUUSD"],
                }
            }
            tv_client = TradingViewClient(ws_fetch_fn=fake_ws, scanner_fetch_fn=fake_scanner)
            svc = MarketWidgetService(daemon, tv_client=tv_client, poll_interval_s=60.0)
            await svc.start()
            try:
                self.assertEqual(
                    [s["symbol"] for s in svc.bridge.symbols],
                    ["NVDA", "ETHUSD", "PEPPERSTONE:XAUUSD"],
                )
                self.assertEqual(svc.bridge.activeSymbol, "NVDA")

                # Simulate Settings Hub saving updated watchlist & broadcasting config_updated
                new_cfg = {
                    "market": {
                        "data_source": "tradingview",
                        "watchlist": ["AAPL", "BTCUSD", "EURUSD"],
                    }
                }
                daemon.config = new_cfg
                await daemon.ipc_bus.publish(
                    "config_updated",
                    {"source": "09_settings_hub", "config": new_cfg, "changed_sections": ["market"]},
                )
                await asyncio.sleep(0.05)

                self.assertEqual(
                    [s["symbol"] for s in svc.bridge.symbols],
                    ["AAPL", "BTCUSD", "EURUSD"],
                )
                self.assertEqual(svc.bridge.activeSymbol, "AAPL")
                self.assertEqual(svc.bridge.connectionMode, "TRADINGVIEW")
            finally:
                await svc.stop()

    async def test_heartbeat_loop_and_disconnect_reconnect_and_token_refresh(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vault = SecretsVault(backend=InMemorySecretBackend())
            # Force proactive refresh immediately (expires in 10s < margin 120s)
            await self._populate_vault(vault, expires_at=time.time() + 10.0)

            connections: list[tuple[asyncio.StreamReader, _FakeStreamWriter, str, int]] = []

            async def fake_transport(
                host: str, port: int, _ssl_ctx: ssl.SSLContext
            ) -> tuple[asyncio.StreamReader, _FakeStreamWriter]:
                reader = asyncio.StreamReader()
                writer = _FakeStreamWriter(reader)
                connections.append((reader, writer, host, port))
                return reader, writer

            async def fake_oauth_refresh(_creds: Any) -> dict[str, Any]:
                return {
                    "accessToken": "acc_refreshed",
                    "refreshToken": "ref_rotated",
                    "expiresIn": 7200,
                }

            client = CTraderClient(
                secrets_vault=vault,
                heartbeat_interval_s=0.025,
                reconnect_base_delay_s=0.02,
                reconnect_max_delay_s=0.05,
                token_refresh_margin_s=120.0,
                transport_factory=fake_transport,
                oauth_refresh_fn=fake_oauth_refresh,
            )

            await client.start()
            try:
                # Wait for initial connection + multiple heartbeats + proactive token refresh
                await asyncio.sleep(0.14)
                self.assertGreaterEqual(len(connections), 1)
                self.assertEqual(connections[0][2], "demo.ctraderapi.com")
                self.assertEqual(connections[0][3], 5035)
                self.assertGreaterEqual(client.heartbeats_sent, 2)
                self.assertGreaterEqual(client.token_refreshes, 1)
                self.assertEqual(await vault.get_secret(VAULT_SERVICE, "access_token"), "acc_refreshed")
                self.assertEqual(await vault.get_secret(VAULT_SERVICE, "refresh_token"), "ref_rotated")

                # Verify framed ProtoHeartbeatEvent (payloadType == 51)
                decoded_types: list[int] = []
                for frame in connections[0][1].frames:
                    (length,) = struct.unpack("!I", frame[:4])
                    ptype, _payload, _mid = decode_proto_message(frame[4 : 4 + length])
                    decoded_types.append(ptype)
                self.assertIn(PROTO_HEARTBEAT_EVENT, decoded_types)

                # Simulate unexpected EOF disconnect -> client must reconnect automatically
                connections[0][0].feed_eof()
                await asyncio.sleep(0.12)
                self.assertGreaterEqual(len(connections), 2)
                self.assertGreaterEqual(client.reconnect_attempts, 1)
            finally:
                await client.stop()

    def test_tradingview_launcher_all_three_tiers(self) -> None:
        spawned: list[list[str]] = []

        def fake_spawn(cmd: list[str]) -> bool:
            spawned.append(cmd)
            return True

        # Tier 1: xdg-mime registered scheme handler
        res1 = launch_tradingview(
            symbol="XAUUSD",
            timeframe="1h",
            run_cmd=lambda _cmd: (0, "tradingview.desktop", ""),
            spawn_cmd=fake_spawn,
            which_fn=lambda _name: None,
        )
        self.assertEqual(res1.tier, "scheme_handler")
        self.assertEqual(
            res1.command,
            ["xdg-open", "tradingview://chart?symbol=PEPPERSTONE:XAUUSD&interval=60"],
        )
        self.assertTrue(res1.launched)

        # Tier 2: desktop binary fallback
        res2 = launch_tradingview(
            symbol="US100",
            timeframe="4h",
            run_cmd=lambda _cmd: (1, "", ""),
            spawn_cmd=fake_spawn,
            which_fn=lambda name: "/usr/bin/tradingview" if name == "tradingview" else None,
        )
        self.assertEqual(res2.tier, "desktop_binary")
        self.assertEqual(
            res2.command,
            [
                "/usr/bin/tradingview",
                "https://www.tradingview.com/chart/?symbol=PEPPERSTONE:US100&interval=240",
            ],
        )
        self.assertTrue(res2.launched)

        # Tier 3: xdg-open web URL fallback
        res3 = launch_tradingview(
            symbol="EURUSD",
            timeframe="30m",
            run_cmd=lambda _cmd: (1, "", ""),
            spawn_cmd=fake_spawn,
            which_fn=lambda _name: None,
        )
        self.assertEqual(res3.tier, "web_fallback")
        self.assertEqual(
            res3.command,
            [
                "xdg-open",
                "https://www.tradingview.com/chart/?symbol=PEPPERSTONE:EURUSD&interval=30",
            ],
        )
        self.assertTrue(res3.launched)
        self.assertEqual(len(spawned), 3)

    async def test_spatial_expand_and_collapse_tucks_clock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            events: list[tuple[str, dict[str, Any]]] = []
            daemon.ipc_bus.subscribe(
                "spatial_expand", lambda topic, payload: events.append((topic, payload))
            )
            daemon.ipc_bus.subscribe(
                "spatial_collapse", lambda topic, payload: events.append((topic, payload))
            )

            svc = MarketWidgetService(daemon, poll_interval_s=60.0)
            await svc.start()
            try:
                self.assertEqual(
                    daemon.spatial_manager.get_widget_mode("01_clock_pomodoro"), "expanded"
                )
                await svc.set_graph_expanded(True)

                expand_triggers = [
                    p.get("trigger") for t, p in events if t == "spatial_expand"
                ]
                self.assertIn(SPATIAL_TRIGGER_EXPANDED, expand_triggers)
                self.assertIn(SPATIAL_TRIGGER_W2, expand_triggers)
                self.assertTrue(daemon.spatial_manager.is_tucked("01_clock_pomodoro"))
                self.assertEqual(
                    daemon.spatial_manager.get_widget_mode("01_clock_pomodoro"),
                    "mini_tucked",
                )

                await svc.set_graph_expanded(False)
                collapse_triggers = [
                    p.get("trigger") for t, p in events if t == "spatial_collapse"
                ]
                self.assertIn(SPATIAL_TRIGGER_EXPANDED, collapse_triggers)
                self.assertIn(SPATIAL_TRIGGER_W2, collapse_triggers)
                self.assertFalse(daemon.spatial_manager.is_tucked("01_clock_pomodoro"))
                self.assertEqual(
                    daemon.spatial_manager.get_widget_mode("01_clock_pomodoro"),
                    "expanded",
                )
            finally:
                await svc.stop()

    async def test_core_daemon_plugin_registration_and_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            plugins = daemon.discover_plugins()
            by_id = {p.widget_id: p for p in plugins}
            self.assertIn("05_market_portfolio", by_id)

            plugin = by_id["05_market_portfolio"]
            self.assertEqual(plugin.anchor, "top_right")
            self.assertIsNone(plugin.slot_group)
            self.assertEqual(plugin.default_keybind, "Meta+F5")
            self.assertEqual(plugin.expanded_size, (480, 310))
            self.assertEqual(plugin.compact_size, (454, 96))
            self.assertEqual(plugin.surface_size, (1356, 930))
            self.assertTrue(plugin.qml_entry.exists())

            reg_direct = register_widget(daemon)
            self.assertEqual(reg_direct.widget_id, "05_market_portfolio")

            svc = await plugin.create_service(daemon)
            await svc.start()
            try:
                ctx_objs = svc.get_qml_context_objects()
                self.assertIn("MarketService", ctx_objs)
            finally:
                await svc.stop()

    def test_qml_compiles_with_zero_errors_and_zero_unicode_glyphs(self) -> None:
        widget_dir = AppPaths.SRC_DIR / "widgets" / "w05_market_pepperstone"
        qml_path = widget_dir / "MarketWidget.qml"
        qml_text = qml_path.read_text(encoding="utf-8")

        # Strict ASCII-only check across all .py and .qml files in w05_market_pepperstone
        for fpath in widget_dir.iterdir():
            if fpath.suffix in (".qml", ".py"):
                content = fpath.read_text(encoding="utf-8")
                non_ascii = [ch for ch in content if ord(ch) > 127]
                self.assertEqual(
                    non_ascii,
                    [],
                    f"Non-ASCII characters found in {fpath.name}: {non_ascii}",
                )

        # Verify every SvgIcon name referenced in MarketWidget.qml exists in assets/icons/
        icon_names = re.findall(
            r'name:\s*(?:[^\n]*?\?\s*"([a-z0-9_]+)"\s*:\s*"([a-z0-9_]+)"|"([a-z0-9_]+)")',
            qml_text,
        )
        flat_names = {n for tup in icon_names for n in tup if n}
        expected_icons = {
            "expand",
            "close",
            "chart_tv",
            "refresh",
            "external_link",
            "chevron_left",
            "chevron_right",
            "info_pulse",
            "settings_gear",
        }
        self.assertTrue(
            expected_icons.issubset(flat_names),
            f"Missing expected SvgIcon names: {expected_icons - flat_names}",
        )
        for icon in flat_names:
            self.assertTrue(
                (AppPaths.ICONS_DIR / f"{icon}.svg").exists(),
                f"Missing SVG icon file: {icon}.svg",
            )

        with tempfile.TemporaryDirectory() as td:
            daemon = self._make_daemon(td)
            svc = MarketWidgetService(daemon, poll_interval_s=60.0)
            svc.sync_from_client()

            engine = QQmlEngine()
            engine.addImportPath(str(AppPaths.UI_DIR))
            engine.addImageProvider("wallpaper", WallpaperProvider())
            ctx = engine.rootContext()
            ctx.setContextProperty("AppPaths", AppPathsContext())
            ctx.setContextProperty("ThemeTokens", ThemeTokens())
            ctx.setContextProperty("WidgetId", "05_market_portfolio")
            for k, v in svc.get_qml_context_objects().items():
                ctx.setContextProperty(k, v)

            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
            errors = [e.toString() for e in comp.errors()]
            self.assertEqual(errors, [], f"QML compilation errors: {errors}")

            obj = comp.create()
            self.assertIsNotNone(obj, "Failed to instantiate MarketWidget.qml")
            self.assertEqual(obj.property("width"), 1356)
            self.assertEqual(obj.property("height"), 930)
            self.assertEqual(obj.property("mainW"), 480)
            self.assertEqual(obj.property("mainH"), 310)
            self.assertFalse(obj.property("isExpanded"))
            self.assertFalse(obj.property("mitosisOpen"))
            self.assertFalse(obj.property("isCompact"))
            self.assertFalse(obj.property("hasCandles"))

            # Simulate CONNECTION_ERROR -> status panel visible, zero fake candles
            svc.bridge.apply_snapshot(
                symbols=[{"symbol": "XAUUSD", "bid": 0.0, "ask": 0.0, "change_pct": 0.0}],
                tick={"bid": 0.0, "ask": 0.0},
                candles=[],
                positions=[],
                account={},
                mode="CONNECTION_ERROR",
                data_source="tradingview",
                status_message="Offline test error",
            )
            self.assertFalse(obj.property("hasCandles"))
            self.assertEqual(obj.property("connectionMode"), "CONNECTION_ERROR")
            self.assertEqual(obj.property("statusMessage"), "Offline test error")

            # Simulate live candles arriving -> hasCandles becomes True
            svc.bridge.apply_snapshot(
                symbols=[{"symbol": "XAUUSD", "bid": 2650.0, "ask": 2650.2, "change_pct": 0.5}],
                tick={"bid": 2650.0, "ask": 2650.2},
                candles=[
                    {
                        "timestamp": 1700000000.0,
                        "open": 2648.0,
                        "high": 2652.0,
                        "low": 2647.0,
                        "close": 2650.0,
                        "volume": 10.0,
                        "ema": 2649.5,
                    }
                ],
                positions=[],
                account={},
                mode="TRADINGVIEW",
                data_source="tradingview",
                status_message="TradingView Live",
            )
            self.assertTrue(obj.property("hasCandles"))

            # Toggle Expanded + Left Mitosis W2 via bridge
            svc.bridge.update_layout_flags(True, True)
            self.assertTrue(obj.property("isExpanded"))
            self.assertTrue(obj.property("mitosisOpen"))
            self.assertEqual(obj.property("mainW"), 960)
            self.assertEqual(obj.property("mainH"), 930)
            self.assertEqual(obj.property("mainX"), 396)
            self.assertEqual(obj.property("w2X"), 0)

            # Toggle Compact W1c mode
            svc.bridge.set_compact_state(True)
            self.assertTrue(obj.property("isCompact"))
            self.assertEqual(obj.property("mainW"), 454)
            self.assertEqual(obj.property("mainH"), 96)

            obj.deleteLater()


if __name__ == "__main__":
    unittest.main()
