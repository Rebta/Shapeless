"""Async Pepperstone cTrader Open API TLS Protobuf client.

Implements:
- OAuth2 credential loading and token persistence strictly via ``SecretsVault``.
- 4-byte length-prefixed TLS Protobuf framing (``ProtoMessage`` envelope).
- Strict 10s ``ProtoHeartbeatEvent`` keepalive loop (configurable for tests).
- Proactive OAuth2 ``refreshToken`` renewal before expiry.
- Jittered exponential backoff reconnect on socket disconnect/errors.
- Candlestick + Heikin-Ashi (``compute_heikin_ashi``) + EMA computation.
- Honest empty/error state when disconnected or unconfigured (no fake curves).
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import ssl
import struct
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from google.protobuf.internal import decoder as pb_decoder
from google.protobuf.internal import encoder as pb_encoder
from google.protobuf.internal import wire_format as pb_wire

from core.daemon.secrets_vault import SecretsVault

logger = logging.getLogger(__name__)

CTRADER_LIVE_HOST = "live.ctraderapi.com"
CTRADER_DEMO_HOST = "demo.ctraderapi.com"
CTRADER_PORT = 5035
CTRADER_OAUTH_TOKEN_URL = "https://openapi.ctrader.com/apps/token"
VAULT_SERVICE = "pepperstone_ctrader"

HEARTBEAT_INTERVAL_S = 10.0

VOLATILE_TIMEFRAMES: list[str] = ["30m", "1h", "2h", "4h", "1d"]
STABLE_TIMEFRAMES: list[str] = ["1h", "2h", "4h", "1d", "1w"]

STABLE_SYMBOLS: frozenset[str] = frozenset(
    {
        "US100",
        "NAS100",
        "US500",
        "SPX500",
        "US30",
        "GER40",
        "DAX40",
        "UK100",
        "FRA40",
        "JPN225",
        "AUS200",
        "AAPL",
        "MSFT",
        "NVDA",
        "TSLA",
        "AMZN",
        "GOOGL",
    }
)

# cTrader Open API PayloadType constants (OpenApiCommonMessages + OpenApiMessages)
PROTO_ERROR_RES = 50
PROTO_HEARTBEAT_EVENT = 51
PROTO_OA_APPLICATION_AUTH_REQ = 2100
PROTO_OA_APPLICATION_AUTH_RES = 2101
PROTO_OA_ACCOUNT_AUTH_REQ = 2102
PROTO_OA_ACCOUNT_AUTH_RES = 2103
PROTO_OA_RECONCILE_REQ = 2124
PROTO_OA_RECONCILE_RES = 2125
PROTO_OA_EXECUTION_EVENT = 2126
PROTO_OA_SUBSCRIBE_SPOTS_REQ = 2127
PROTO_OA_SUBSCRIBE_SPOTS_RES = 2128
PROTO_OA_SPOT_EVENT = 2131
PROTO_OA_GET_TRENDBARS_REQ = 2137
PROTO_OA_GET_TRENDBARS_RES = 2138
PROTO_OA_ERROR_RES = 2142
PROTO_OA_REFRESH_TOKEN_REQ = 2173
PROTO_OA_REFRESH_TOKEN_RES = 2174

TIMEFRAME_TO_CTRADER_PERIOD: dict[str, int] = {
    "1m": 1,
    "5m": 5,
    "15m": 7,
    "30m": 8,
    "1h": 9,
    "2h": 10,
    "4h": 11,
    "1d": 12,
    "1w": 13,
}

DEFAULT_WATCHLIST: list[dict[str, Any]] = [
    {"symbol": "XAUUSD", "symbol_id": 41, "base": 2648.50, "pip": 0.01, "spread": 0.28, "volatile": True},
    {"symbol": "EURUSD", "symbol_id": 1, "base": 1.0584, "pip": 0.0001, "spread": 0.00012, "volatile": True},
    {"symbol": "GBPUSD", "symbol_id": 2, "base": 1.2672, "pip": 0.0001, "spread": 0.00016, "volatile": True},
    {"symbol": "BTCUSD", "symbol_id": 223, "base": 91450.0, "pip": 1.0, "spread": 24.0, "volatile": True},
    {"symbol": "US100", "symbol_id": 100, "base": 20845.0, "pip": 0.1, "spread": 1.4, "volatile": False},
    {"symbol": "US500", "symbol_id": 101, "base": 5928.5, "pip": 0.1, "spread": 0.5, "volatile": False},
    {"symbol": "GER40", "symbol_id": 102, "base": 19240.0, "pip": 0.1, "spread": 1.2, "volatile": False},
]


def is_stable_symbol(symbol: str) -> bool:
    """Return True for indices/shares (stable timeframes), False for FX/Gold/Crypto."""
    clean = symbol.strip().upper()
    if ":" in clean:
        clean = clean.split(":", 1)[1]
    return clean in STABLE_SYMBOLS


def get_timeframes_for_symbol(symbol: str) -> list[str]:
    """Return adaptive timeframe strip for a symbol."""
    return list(STABLE_TIMEFRAMES if is_stable_symbol(symbol) else VOLATILE_TIMEFRAMES)


@dataclass
class Candle:
    """Single OHLCV candle bar."""

    timestamp: float
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
        }


@dataclass
class Position:
    """Open Pepperstone position row."""

    position_id: str
    symbol: str
    side: str
    lots: float
    entry_price: float
    mark_price: float
    bid: float
    ask: float
    sl: float | None = None
    tp: float | None = None
    swap: float = 0.0
    margin: float = 0.0
    unrealized_pnl: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "position_id": self.position_id,
            "symbol": self.symbol,
            "side": self.side,
            "lots": self.lots,
            "entry_price": self.entry_price,
            "mark_price": self.mark_price,
            "bid": self.bid,
            "ask": self.ask,
            "sl": self.sl,
            "tp": self.tp,
            "swap": self.swap,
            "margin": self.margin,
            "unrealized_pnl": self.unrealized_pnl,
        }


@dataclass
class AccountSummary:
    """Pepperstone account margin & equity telemetry."""

    account_id: str = "DEMO"
    balance: float = 10000.0
    equity: float = 10248.40
    margin_used: float = 840.0
    free_margin: float = 9408.40
    margin_level_pct: float = 1220.05
    unrealized_pnl: float = 248.40
    currency: str = "EUR"

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "balance": self.balance,
            "equity": self.equity,
            "margin_used": self.margin_used,
            "free_margin": self.free_margin,
            "margin_level_pct": self.margin_level_pct,
            "unrealized_pnl": self.unrealized_pnl,
            "currency": self.currency,
        }


@dataclass
class CTraderCredentials:
    """OAuth2 + account credentials retrieved from SecretsVault."""

    client_id: str
    client_secret: str
    access_token: str
    refresh_token: str
    account_id: int
    expires_at: float = 0.0
    environment: str = "live"

    @property
    def host(self) -> str:
        return CTRADER_DEMO_HOST if self.environment.lower() == "demo" else CTRADER_LIVE_HOST


def compute_heikin_ashi(candles: Sequence[Candle | dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert OHLCV candles to Heikin-Ashi bars using the canonical formula.

    HA_Close = (O + H + L + C) / 4
    HA_Open  = (prev_HA_O + prev_HA_C) / 2   (first bar uses (O + C) / 2)
    HA_High  = max(H, HA_O, HA_C)
    HA_Low   = min(L, HA_O, HA_C)
    """
    result: list[dict[str, Any]] = []
    prev_ha_open: float | None = None
    prev_ha_close: float | None = None

    for bar in candles:
        if isinstance(bar, Candle):
            ts = float(bar.timestamp)
            o, h, l, c, vol = float(bar.open), float(bar.high), float(bar.low), float(bar.close), float(bar.volume)
        else:
            ts = float(bar.get("timestamp", 0.0))
            o = float(bar["open"])
            h = float(bar["high"])
            l = float(bar["low"])
            c = float(bar["close"])
            vol = float(bar.get("volume", 0.0))

        ha_close = (o + h + l + c) / 4.0
        if prev_ha_open is None or prev_ha_close is None:
            ha_open = (o + c) / 2.0
        else:
            ha_open = (prev_ha_open + prev_ha_close) / 2.0
        ha_high = max(h, ha_open, ha_close)
        ha_low = min(l, ha_open, ha_close)

        result.append(
            {
                "timestamp": ts,
                "open": ha_open,
                "high": ha_high,
                "low": ha_low,
                "close": ha_close,
                "volume": vol,
            }
        )
        prev_ha_open = ha_open
        prev_ha_close = ha_close

    return result


def compute_ema(closes: Sequence[float], period: int = 12) -> list[float]:
    """Compute Exponential Moving Average series matching input length."""
    if not closes:
        return []
    k = 2.0 / (max(1, period) + 1.0)
    ema: list[float] = [float(closes[0])]
    for price in closes[1:]:
        ema.append(float(price) * k + ema[-1] * (1.0 - k))
    return ema


# ---------------------------------------------------------------------------
# Minimal Protobuf wire codec using google.protobuf.internal
# ---------------------------------------------------------------------------


def _encode_varint_field(buf: bytearray, field_num: int, value: int) -> None:
    buf.extend(pb_encoder.TagBytes(field_num, pb_wire.WIRETYPE_VARINT))
    pb_encoder._EncodeVarint(buf.extend, value)


def _encode_bytes_field(buf: bytearray, field_num: int, data: bytes) -> None:
    if not data:
        return
    buf.extend(pb_encoder.TagBytes(field_num, pb_wire.WIRETYPE_LENGTH_DELIMITED))
    pb_encoder._EncodeVarint(buf.extend, len(data))
    buf.extend(data)


def _encode_string_field(buf: bytearray, field_num: int, text: str) -> None:
    if not text:
        return
    _encode_bytes_field(buf, field_num, text.encode("utf-8"))


def _decode_wire_fields(data: bytes) -> dict[int, list[tuple[int, Any]]]:
    """Decode raw Protobuf wire fields keyed by field number."""
    fields: dict[int, list[tuple[int, Any]]] = {}
    pos = 0
    end = len(data)
    while pos < end:
        tag_bytes, pos = pb_decoder._DecodeVarint(data, pos)
        field_num, wire_type = pb_wire.UnpackTag(tag_bytes)
        if wire_type == pb_wire.WIRETYPE_VARINT:
            val, pos = pb_decoder._DecodeVarint(data, pos)
            fields.setdefault(field_num, []).append((wire_type, val))
        elif wire_type == pb_wire.WIRETYPE_LENGTH_DELIMITED:
            length, pos = pb_decoder._DecodeVarint(data, pos)
            chunk = data[pos : pos + length]
            pos += length
            fields.setdefault(field_num, []).append((wire_type, chunk))
        elif wire_type == pb_wire.WIRETYPE_FIXED64:
            val = struct.unpack("<Q", data[pos : pos + 8])[0]
            pos += 8
            fields.setdefault(field_num, []).append((wire_type, val))
        elif wire_type == pb_wire.WIRETYPE_FIXED32:
            val = struct.unpack("<I", data[pos : pos + 4])[0]
            pos += 4
            fields.setdefault(field_num, []).append((wire_type, val))
        else:
            break
    return fields


def encode_proto_message(
    payload_type: int, payload: bytes = b"", client_msg_id: str = ""
) -> bytes:
    """Encode a cTrader ``ProtoMessage`` envelope."""
    buf = bytearray()
    _encode_varint_field(buf, 1, int(payload_type))
    if payload:
        _encode_bytes_field(buf, 2, payload)
    if client_msg_id:
        _encode_string_field(buf, 3, client_msg_id)
    return bytes(buf)


def decode_proto_message(raw: bytes) -> tuple[int, bytes, str]:
    """Decode a cTrader ``ProtoMessage`` envelope -> (payload_type, payload, client_msg_id)."""
    fields = _decode_wire_fields(raw)
    payload_type = 0
    payload = b""
    client_msg_id = ""
    if 1 in fields:
        payload_type = int(fields[1][0][1])
    if 2 in fields and isinstance(fields[2][0][1], (bytes, bytearray)):
        payload = bytes(fields[2][0][1])
    if 3 in fields and isinstance(fields[3][0][1], (bytes, bytearray)):
        client_msg_id = bytes(fields[3][0][1]).decode("utf-8", errors="replace")
    return payload_type, payload, client_msg_id


def frame_proto_message(
    payload_type: int, payload: bytes = b"", client_msg_id: str = ""
) -> bytes:
    """Wrap a ``ProtoMessage`` with 4-byte big-endian length header."""
    msg = encode_proto_message(payload_type, payload, client_msg_id)
    return struct.pack("!I", len(msg)) + msg


async def read_framed_proto_message(reader: asyncio.StreamReader) -> tuple[int, bytes, str]:
    """Read one 4-byte length-prefixed ``ProtoMessage`` from ``StreamReader``."""
    header = await reader.readexactly(4)
    (length,) = struct.unpack("!I", header)
    if length <= 0 or length > 16 * 1024 * 1024:
        raise ValueError(f"Invalid ProtoMessage frame length: {length}")
    body = await reader.readexactly(length)
    return decode_proto_message(body)


def encode_app_auth_req(client_id: str, client_secret: str) -> bytes:
    buf = bytearray()
    _encode_varint_field(buf, 1, PROTO_OA_APPLICATION_AUTH_REQ)
    _encode_string_field(buf, 2, client_id)
    _encode_string_field(buf, 3, client_secret)
    return bytes(buf)


def encode_account_auth_req(account_id: int, access_token: str) -> bytes:
    buf = bytearray()
    _encode_varint_field(buf, 1, PROTO_OA_ACCOUNT_AUTH_REQ)
    _encode_varint_field(buf, 2, int(account_id))
    _encode_string_field(buf, 3, access_token)
    return bytes(buf)


def encode_reconcile_req(account_id: int) -> bytes:
    buf = bytearray()
    _encode_varint_field(buf, 1, PROTO_OA_RECONCILE_REQ)
    _encode_varint_field(buf, 2, int(account_id))
    return bytes(buf)


def encode_subscribe_spots_req(account_id: int, symbol_ids: Sequence[int]) -> bytes:
    buf = bytearray()
    _encode_varint_field(buf, 1, PROTO_OA_SUBSCRIBE_SPOTS_REQ)
    _encode_varint_field(buf, 2, int(account_id))
    for sid in symbol_ids:
        _encode_varint_field(buf, 3, int(sid))
    return bytes(buf)


def encode_get_trendbars_req(
    account_id: int, symbol_id: int, period_code: int, from_ms: int, to_ms: int, count: int = 80
) -> bytes:
    buf = bytearray()
    _encode_varint_field(buf, 1, PROTO_OA_GET_TRENDBARS_REQ)
    _encode_varint_field(buf, 2, int(account_id))
    _encode_varint_field(buf, 3, int(from_ms))
    _encode_varint_field(buf, 4, int(to_ms))
    _encode_varint_field(buf, 5, int(period_code))
    _encode_varint_field(buf, 6, int(symbol_id))
    _encode_varint_field(buf, 7, int(count))
    return bytes(buf)


def encode_refresh_token_req(refresh_token: str) -> bytes:
    buf = bytearray()
    _encode_varint_field(buf, 1, PROTO_OA_REFRESH_TOKEN_REQ)
    _encode_string_field(buf, 2, refresh_token)
    return bytes(buf)


# ---------------------------------------------------------------------------
# Async Client with Heartbeat, Proactive OAuth2 Refresh & Backoff Reconnect
# ---------------------------------------------------------------------------

TransportFactory = Callable[
    [str, int, ssl.SSLContext],
    Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]],
]
OAuthRefreshFn = Callable[[CTraderCredentials], Awaitable[dict[str, Any]]]


class CTraderClient:
    """Async Pepperstone cTrader Open API client with Demo/Setup fallback."""

    def __init__(
        self,
        secrets_vault: SecretsVault | None = None,
        heartbeat_interval_s: float = HEARTBEAT_INTERVAL_S,
        reconnect_base_delay_s: float = 1.0,
        reconnect_max_delay_s: float = 30.0,
        token_refresh_margin_s: float = 120.0,
        transport_factory: TransportFactory | None = None,
        oauth_refresh_fn: OAuthRefreshFn | None = None,
        on_state_change: Callable[[str], Awaitable[None] | None] | None = None,
    ) -> None:
        self._vault = secrets_vault
        self.heartbeat_interval_s = max(0.005, float(heartbeat_interval_s))
        self.reconnect_base_delay_s = max(0.005, float(reconnect_base_delay_s))
        self.reconnect_max_delay_s = max(self.reconnect_base_delay_s, float(reconnect_max_delay_s))
        self.token_refresh_margin_s = float(token_refresh_margin_s)
        self._transport_factory = transport_factory or self._default_transport_factory
        self._oauth_refresh_fn = oauth_refresh_fn or self._default_oauth_refresh
        self._on_state_change = on_state_change

        self._credentials: CTraderCredentials | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._running: bool = False
        self._connected: bool = False
        self._mode: str = "SETUP_REQUIRED"

        self._session_task: asyncio.Task[None] | None = None
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._refresh_task: asyncio.Task[None] | None = None

        # Telemetry counters useful for diagnostics and deterministic testing
        self.heartbeats_sent: int = 0
        self.reconnect_attempts: int = 0
        self.token_refreshes: int = 0

        # Live/cached market snapshot (strictly empty until live API delivers data)
        self._watchlist: list[str] = [item["symbol"] for item in DEFAULT_WATCHLIST]
        self._last_error: str = ""
        self._candles_cache: dict[tuple[str, str], list[Candle]] = {}
        self._ticks: dict[str, dict[str, float]] = {}
        self._positions: list[Position] = []
        self._account: AccountSummary = AccountSummary(
            account_id="",
            balance=0.0,
            equity=0.0,
            margin_used=0.0,
            free_margin=0.0,
            margin_level_pct=0.0,
            unrealized_pnl=0.0,
            currency="EUR",
        )

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def credentials(self) -> CTraderCredentials | None:
        return self._credentials

    @property
    def last_error(self) -> str:
        return self._last_error

    def set_watchlist(self, symbols: Sequence[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in symbols:
            sym = str(raw).strip().upper()
            if sym and sym not in seen:
                seen.add(sym)
                cleaned.append(sym)
        if cleaned:
            self._watchlist = cleaned
        return list(self._watchlist)

    async def _default_transport_factory(
        self, host: str, port: int, ssl_ctx: ssl.SSLContext
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        return await asyncio.open_connection(host, port, ssl=ssl_ctx)

    async def _default_oauth_refresh(self, creds: CTraderCredentials) -> dict[str, Any]:
        import aiohttp

        params = {
            "grant_type": "refresh_token",
            "refresh_token": creds.refresh_token,
            "client_id": creds.client_id,
            "client_secret": creds.client_secret,
        }
        async with aiohttp.ClientSession() as session:
            async with session.get(CTRADER_OAUTH_TOKEN_URL, params=params, timeout=10) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"cTrader OAuth refresh HTTP {resp.status}")
                return await resp.json()

    async def load_credentials(self) -> CTraderCredentials | None:
        """Load Pepperstone cTrader OAuth2 credentials strictly from SecretsVault."""
        if self._vault is None:
            self._credentials = None
            return None

        client_id = (await self._vault.get_secret(VAULT_SERVICE, "client_id") or "").strip()
        client_secret = (await self._vault.get_secret(VAULT_SERVICE, "client_secret") or "").strip()
        access_token = (await self._vault.get_secret(VAULT_SERVICE, "access_token") or "").strip()
        refresh_token = (await self._vault.get_secret(VAULT_SERVICE, "refresh_token") or "").strip()
        account_raw = (await self._vault.get_secret(VAULT_SERVICE, "account_id") or "").strip()
        expires_raw = (await self._vault.get_secret(VAULT_SERVICE, "token_expires_at") or "").strip()
        env_raw = (await self._vault.get_secret(VAULT_SERVICE, "environment") or "live").strip()

        if not (client_id and client_secret and access_token and account_raw):
            self._credentials = None
            return None

        try:
            account_id = int(account_raw)
        except ValueError:
            logger.warning("Invalid ctidTraderAccountId in SecretsVault: %s", account_raw)
            self._credentials = None
            return None

        try:
            expires_at = float(expires_raw) if expires_raw else time.time() + 3600.0
        except ValueError:
            expires_at = time.time() + 3600.0

        self._credentials = CTraderCredentials(
            client_id=client_id,
            client_secret=client_secret,
            access_token=access_token,
            refresh_token=refresh_token,
            account_id=account_id,
            expires_at=expires_at,
            environment=env_raw or "live",
        )
        return self._credentials

    async def refresh_oauth_token(self) -> bool:
        """Proactively renew OAuth2 access_token and persist to SecretsVault."""
        if self._credentials is None or not self._credentials.refresh_token:
            return False
        data = await self._oauth_refresh_fn(self._credentials)
        new_access = str(data.get("accessToken") or data.get("access_token") or "").strip()
        new_refresh = str(
            data.get("refreshToken") or data.get("refresh_token") or self._credentials.refresh_token
        ).strip()
        expires_in = float(data.get("expiresIn") or data.get("expires_in") or 3600.0)
        if not new_access:
            return False

        self._credentials.access_token = new_access
        self._credentials.refresh_token = new_refresh
        self._credentials.expires_at = time.time() + expires_in
        self.token_refreshes += 1

        if self._vault is not None:
            await self._vault.set_secret(VAULT_SERVICE, "access_token", new_access)
            await self._vault.set_secret(VAULT_SERVICE, "refresh_token", new_refresh)
            await self._vault.set_secret(
                VAULT_SERVICE, "token_expires_at", str(int(self._credentials.expires_at))
            )
        return True

    async def start(self) -> None:
        """Start client session (Live cTrader TLS if configured, else SETUP_REQUIRED)."""
        if self._running:
            return
        self._running = True
        creds = await self.load_credentials()
        if creds is None:
            self._mode = "SETUP_REQUIRED"
            self._last_error = "Pepperstone cTrader credentials are not configured."
            self._connected = False
            await self._emit_change()
            return

        self._mode = "CONNECTING"
        self._last_error = ""
        self._session_task = asyncio.create_task(self._connection_loop())
        self._refresh_task = asyncio.create_task(self._proactive_refresh_loop())

    async def stop(self) -> None:
        """Stop all background tasks and close TLS socket."""
        self._running = False
        self._connected = False
        for task_attr in ("_heartbeat_task", "_refresh_task", "_session_task"):
            task = getattr(self, task_attr)
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                setattr(self, task_attr, None)
        await self._close_transport()

    async def _close_transport(self) -> None:
        if self._writer is not None:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                pass
            self._writer = None
            self._reader = None

    async def _emit_change(self) -> None:
        if self._on_state_change is not None:
            res = self._on_state_change(self._mode)
            if asyncio.iscoroutine(res):
                await res

    async def _connection_loop(self) -> None:
        """Maintain TLS connection with jittered exponential backoff reconnect."""
        attempt = 0
        while self._running and self._credentials is not None:
            try:
                await self._connect_and_run_once(self._credentials)
                attempt = 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = str(exc) or "cTrader connection lost"
                logger.warning("cTrader connection lost: %s", exc)
            finally:
                self._connected = False
                if self._heartbeat_task is not None:
                    self._heartbeat_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await self._heartbeat_task
                    self._heartbeat_task = None
                await self._close_transport()

            if not self._running:
                break

            self._mode = "RECONNECTING"
            self.reconnect_attempts += 1
            await self._emit_change()
            exp = min(self.reconnect_max_delay_s, self.reconnect_base_delay_s * (2**attempt))
            jitter = random.uniform(0.75, 1.25)
            await asyncio.sleep(exp * jitter)
            attempt += 1

    async def _connect_and_run_once(self, creds: CTraderCredentials) -> None:
        ssl_ctx = ssl.create_default_context()
        self._reader, self._writer = await self._transport_factory(
            creds.host, CTRADER_PORT, ssl_ctx
        )
        self._connected = True
        self._mode = "LIVE"

        # Authenticate Application + Account + Reconcile
        await self._send_frame(
            PROTO_OA_APPLICATION_AUTH_REQ,
            encode_app_auth_req(creds.client_id, creds.client_secret),
        )
        await self._send_frame(
            PROTO_OA_ACCOUNT_AUTH_REQ,
            encode_account_auth_req(creds.account_id, creds.access_token),
        )
        await self._send_frame(
            PROTO_OA_RECONCILE_REQ,
            encode_reconcile_req(creds.account_id),
        )
        await self._send_frame(
            PROTO_OA_SUBSCRIBE_SPOTS_REQ,
            encode_subscribe_spots_req(creds.account_id, [item["symbol_id"] for item in DEFAULT_WATCHLIST]),
        )
        await self._emit_change()

        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

        assert self._reader is not None
        while self._running:
            payload_type, payload, _msg_id = await read_framed_proto_message(self._reader)
            await self._handle_proto_message(payload_type, payload)

    async def _send_frame(
        self, payload_type: int, payload: bytes = b"", client_msg_id: str = ""
    ) -> None:
        if self._writer is None:
            raise ConnectionError("cTrader writer is not connected")
        msg_id = client_msg_id or uuid.uuid4().hex[:12]
        frame = frame_proto_message(payload_type, payload, msg_id)
        self._writer.write(frame)
        await self._writer.drain()

    async def send_heartbeat(self) -> None:
        """Send a single ``ProtoHeartbeatEvent`` frame."""
        await self._send_frame(PROTO_HEARTBEAT_EVENT, b"")
        self.heartbeats_sent += 1

    async def _heartbeat_loop(self) -> None:
        """Strictly send ``ProtoHeartbeatEvent`` every ``heartbeat_interval_s`` (10s)."""
        while self._running and self._connected:
            await asyncio.sleep(self.heartbeat_interval_s)
            if not (self._running and self._connected):
                break
            await self.send_heartbeat()

    async def _proactive_refresh_loop(self) -> None:
        """Check token expiry and renew proactively before expiration."""
        while self._running and self._credentials is not None:
            now = time.time()
            remaining = self._credentials.expires_at - now
            if remaining <= self.token_refresh_margin_s:
                with contextlib.suppress(Exception):
                    await self.refresh_oauth_token()
                await asyncio.sleep(max(1.0, self.heartbeat_interval_s))
            else:
                sleep_for = min(60.0, max(0.5, remaining - self.token_refresh_margin_s))
                await asyncio.sleep(sleep_for)

    async def _handle_proto_message(self, payload_type: int, payload: bytes) -> None:
        if payload_type == PROTO_HEARTBEAT_EVENT:
            return
        if payload_type == PROTO_OA_SPOT_EVENT:
            fields = _decode_wire_fields(payload)
            sid = int(fields.get(2, [(0, 0)])[0][1])
            bid_raw = fields.get(3, [(0, 0)])[0][1] if 3 in fields else None
            ask_raw = fields.get(4, [(0, 0)])[0][1] if 4 in fields else None
            for item in DEFAULT_WATCHLIST:
                if item["symbol_id"] == sid:
                    sym = item["symbol"]
                    cur = self._ticks.setdefault(sym, {"bid": item["base"], "ask": item["base"] + item["spread"]})
                    if bid_raw is not None:
                        cur["bid"] = float(bid_raw) / 100000.0
                    if ask_raw is not None:
                        cur["ask"] = float(ask_raw) / 100000.0
                    await self._emit_change()
                    break
        elif payload_type == PROTO_OA_GET_TRENDBARS_RES:
            fields = _decode_wire_fields(payload)
            sid = int(fields.get(5, [(0, 0)])[0][1]) if 5 in fields else 0
            period_code = int(fields.get(2, [(0, 9)])[0][1]) if 2 in fields else 9
            sym = next(
                (item["symbol"] for item in DEFAULT_WATCHLIST if item["symbol_id"] == sid),
                "",
            )
            tf = next(
                (k for k, v in TIMEFRAME_TO_CTRADER_PERIOD.items() if v == period_code),
                "1h",
            )
            if sym and 4 in fields:
                parsed_bars: list[Candle] = []
                for _, raw_bar in fields[4]:
                    if not isinstance(raw_bar, (bytes, bytearray)):
                        continue
                    bf = _decode_wire_fields(bytes(raw_bar))
                    vol = float(bf[1][0][1]) if 1 in bf else 0.0
                    low_raw = int(bf[3][0][1]) if 3 in bf else 0
                    d_open = int(bf[4][0][1]) if 4 in bf else 0
                    d_close = int(bf[5][0][1]) if 5 in bf else 0
                    d_high = int(bf[6][0][1]) if 6 in bf else 0
                    ts_min = int(bf[7][0][1]) if 7 in bf else 0
                    low_p = low_raw / 100000.0
                    open_p = (low_raw + d_open) / 100000.0
                    close_p = (low_raw + d_close) / 100000.0
                    high_p = (low_raw + d_high) / 100000.0
                    parsed_bars.append(
                        Candle(
                            timestamp=float(ts_min * 60),
                            open=open_p,
                            high=high_p,
                            low=low_p,
                            close=close_p,
                            volume=vol,
                        )
                    )
                parsed_bars.sort(key=lambda b: b.timestamp)
                if parsed_bars:
                    self._candles_cache[(sym, tf)] = parsed_bars
                    await self._emit_change()
        elif payload_type in (PROTO_OA_ERROR_RES, PROTO_ERROR_RES):
            fields = _decode_wire_fields(payload)
            err_code = (
                bytes(fields[2][0][1]).decode("utf-8", errors="replace")
                if 2 in fields and isinstance(fields[2][0][1], (bytes, bytearray))
                else "CTRADER_ERROR"
            )
            desc = (
                bytes(fields[3][0][1]).decode("utf-8", errors="replace")
                if 3 in fields and isinstance(fields[3][0][1], (bytes, bytearray))
                else ""
            )
            self._last_error = f"{err_code}: {desc}".strip(": ")
            await self._emit_change()
        elif payload_type in (PROTO_OA_RECONCILE_RES, PROTO_OA_EXECUTION_EVENT):
            await self._emit_change()

    async def request_trendbars(
        self, symbol: str, timeframe: str, count: int = 80
    ) -> bool:
        """Request historical OHLCV trendbars when connected to live cTrader."""
        if not self._connected or self._credentials is None or self._writer is None:
            return False
        clean = symbol.strip().upper()
        if ":" in clean:
            clean = clean.split(":", 1)[1]
        spec = next((x for x in DEFAULT_WATCHLIST if x["symbol"] == clean), None)
        if spec is None:
            return False
        period_code = TIMEFRAME_TO_CTRADER_PERIOD.get(timeframe, 9)
        step_s = {
            "1m": 60,
            "5m": 300,
            "15m": 900,
            "30m": 1800,
            "1h": 3600,
            "2h": 7200,
            "4h": 14400,
            "1d": 86400,
            "1w": 604800,
        }.get(timeframe, 3600)
        to_ms = int(time.time() * 1000)
        from_ms = to_ms - int(count * step_s * 1000)
        await self._send_frame(
            PROTO_OA_GET_TRENDBARS_REQ,
            encode_get_trendbars_req(
                self._credentials.account_id,
                int(spec["symbol_id"]),
                period_code,
                from_ms,
                to_ms,
                count=count,
            ),
        )
        return True

    # -----------------------------------------------------------------------
    # Market Snapshot Helpers (Zero fake/synthetic curves on disconnect)
    # -----------------------------------------------------------------------

    def get_watchlist(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for sym in self._watchlist:
            t = self._ticks.get(sym, {"bid": 0.0, "ask": 0.0, "change_pct": 0.0})
            rows.append(
                {
                    "symbol": sym,
                    "bid": float(t.get("bid", 0.0)),
                    "ask": float(t.get("ask", 0.0)),
                    "change_pct": float(t.get("change_pct", 0.0)),
                    "is_volatile": not is_stable_symbol(sym),
                }
            )
        return rows

    def get_tick(self, symbol: str) -> dict[str, float]:
        clean = symbol.strip().upper()
        return dict(self._ticks.get(clean, {"bid": 0.0, "ask": 0.0, "change_pct": 0.0}))

    def get_candles(
        self, symbol: str, timeframe: str, chart_mode: str = "Candles", ema_period: int = 12
    ) -> list[dict[str, Any]]:
        clean = symbol.strip().upper()
        allowed_tfs = get_timeframes_for_symbol(clean)
        tf = timeframe if timeframe in allowed_tfs else allowed_tfs[0]
        raw = self._candles_cache.get((clean, tf), [])
        if not raw:
            return []

        if chart_mode.lower().startswith("heikin"):
            bars = compute_heikin_ashi(raw)
        else:
            bars = [c.to_dict() for c in raw]

        emas = compute_ema([b["close"] for b in bars], period=ema_period)
        for bar, ema_val in zip(bars, emas):
            bar["ema"] = ema_val
        return bars

    def get_positions(self) -> list[dict[str, Any]]:
        return [p.to_dict() for p in self._positions]

    def get_account_summary(self) -> dict[str, Any]:
        return self._account.to_dict()
