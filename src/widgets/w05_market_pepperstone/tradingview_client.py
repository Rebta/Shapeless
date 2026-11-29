"""Async TradingView live market data client with Yahoo Finance public fallback.

Primary source:
- TradingView public WebSocket (``wss://data.tradingview.com/socket.io/websocket``)
  using the ``~m~<len>~m~<json>`` protocol (``chart_create_session``,
  ``resolve_symbol``, ``create_series``) for real OHLCV candles across
  ``30m``, ``1h``, ``2h``, ``4h``, ``1d``, and ``1w`` timeframes.
- TradingView Scanner REST (``https://scanner.tradingview.com/global/scan``)
  for live watchlist bid/ask/last quotes and 24h change percentages.

Secondary fallback (when TradingView WS is unreachable or rate-limited):
- Yahoo Finance public chart API
  (``https://query1.finance.yahoo.com/v8/finance/chart/<ticker>``) with clean
  symbol mapping (``XAUUSD -> GC=F``, ``EURUSD -> EURUSD=X``, etc.) and
  server-side bucket aggregation for ``2h`` and ``4h`` bars.

Zero credentials required. Never fabricates synthetic/fake curves on error.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import aiohttp

from widgets.w05_market_pepperstone.ctrader_client import (
    Candle,
    compute_ema,
    compute_heikin_ashi,
    get_timeframes_for_symbol,
    is_stable_symbol,
)

logger = logging.getLogger(__name__)

TV_WS_URL = "wss://data.tradingview.com/socket.io/websocket"
TV_ORIGIN = "https://www.tradingview.com"
TV_SCANNER_URL = "https://scanner.tradingview.com/global/scan"
TV_SYMBOL_SEARCH_URL = "https://symbol-search.tradingview.com/symbol_search/v3/"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

DEFAULT_WATCHLIST_SYMBOLS: tuple[str, ...] = (
    "XAUUSD",
    "EURUSD",
    "GBPUSD",
    "BTCUSD",
    "US100",
    "US500",
    "GER40",
)

TV_INTERVAL_MAP: dict[str, str] = {
    "1m": "1",
    "5m": "5",
    "15m": "15",
    "30m": "30",
    "1h": "60",
    "2h": "120",
    "4h": "240",
    "1d": "1D",
    "1w": "1W",
}

TV_SYMBOL_MAP: dict[str, str] = {
    "XAUUSD": "PEPPERSTONE:XAUUSD",
    "XAGUSD": "PEPPERSTONE:XAGUSD",
    "EURUSD": "PEPPERSTONE:EURUSD",
    "GBPUSD": "PEPPERSTONE:GBPUSD",
    "USDJPY": "PEPPERSTONE:USDJPY",
    "AUDUSD": "PEPPERSTONE:AUDUSD",
    "USDCAD": "PEPPERSTONE:USDCAD",
    "USDCHF": "PEPPERSTONE:USDCHF",
    "BTCUSD": "BITSTAMP:BTCUSD",
    "ETHUSD": "BITSTAMP:ETHUSD",
    "SOLUSD": "COINBASE:SOLUSD",
    "US100": "PEPPERSTONE:US100",
    "NAS100": "PEPPERSTONE:NAS100",
    "US500": "PEPPERSTONE:US500",
    "SPX500": "PEPPERSTONE:SPX500",
    "US30": "PEPPERSTONE:US30",
    "GER40": "PEPPERSTONE:GER40",
    "DAX40": "PEPPERSTONE:GER40",
    "UK100": "PEPPERSTONE:UK100",
    "FRA40": "PEPPERSTONE:FRA40",
    "JPN225": "PEPPERSTONE:JPN225",
}

TV_ALT_SYMBOL_MAP: dict[str, str] = {
    "XAUUSD": "OANDA:XAUUSD",
    "XAGUSD": "OANDA:XAGUSD",
    "EURUSD": "FX:EURUSD",
    "GBPUSD": "FX:GBPUSD",
    "USDJPY": "FX:USDJPY",
    "BTCUSD": "COINBASE:BTCUSD",
    "ETHUSD": "COINBASE:ETHUSD",
    "US100": "CAPITALCOM:US100",
    "US500": "CAPITALCOM:US500",
    "GER40": "CAPITALCOM:DE40",
}

YAHOO_SYMBOL_MAP: dict[str, str] = {
    "XAUUSD": "GC=F",
    "XAGUSD": "SI=F",
    "EURUSD": "EURUSD=X",
    "GBPUSD": "GBPUSD=X",
    "USDJPY": "USDJPY=X",
    "AUDUSD": "AUDUSD=X",
    "USDCAD": "USDCAD=X",
    "USDCHF": "USDCHF=X",
    "BTCUSD": "BTC-USD",
    "ETHUSD": "ETH-USD",
    "SOLUSD": "SOL-USD",
    "BTCUSDT": "BTC-USD",
    "ETHUSDT": "ETH-USD",
    "US100": "NQ=F",
    "NAS100": "NQ=F",
    "US500": "ES=F",
    "SPX500": "ES=F",
    "US30": "YM=F",
    "GER40": "^GDAXI",
    "DAX40": "^GDAXI",
    "UK100": "^FTSE",
    "FRA40": "^FCHI",
    "JPN225": "^N225",
}

YAHOO_INTERVAL_MAP: dict[str, tuple[str, str, int]] = {
    "1m": ("1m", "1d", 0),
    "5m": ("5m", "5d", 0),
    "15m": ("15m", "5d", 0),
    "30m": ("30m", "5d", 0),
    "1h": ("60m", "1mo", 0),
    "2h": ("60m", "1mo", 7200),
    "4h": ("60m", "1mo", 14400),
    "1d": ("1d", "6mo", 0),
    "1w": ("1wk", "2y", 0),
}

WsFetchFn = Callable[[str, str, int], Awaitable[list[Candle]]]
ScannerFetchFn = Callable[[Sequence[str]], Awaitable[dict[str, dict[str, float]]]]
YahooFetchFn = Callable[[str, str], Awaitable[tuple[list[Candle], dict[str, float]]]]


def normalize_watchlist(raw_watchlist: Any) -> list[str]:
    """Normalize a configured watchlist (list or delimited string) into unique symbols."""
    items: list[str] = []
    if isinstance(raw_watchlist, str):
        parts = raw_watchlist.replace(";", ",").replace("\n", ",").split(",")
        items = [p.strip().upper() for p in parts]
    elif isinstance(raw_watchlist, Sequence):
        for entry in raw_watchlist:
            if isinstance(entry, dict):
                val = str(entry.get("symbol", "")).strip().upper()
            else:
                val = str(entry).strip().upper()
            if val:
                items.append(val)

    seen: set[str] = set()
    cleaned: list[str] = []
    for sym in items:
        if sym and sym not in seen:
            seen.add(sym)
            cleaned.append(sym)
    return cleaned or list(DEFAULT_WATCHLIST_SYMBOLS)


def resolve_tradingview_symbol(symbol: str, *, use_alt: bool = False) -> str:
    """Resolve a user/watchlist symbol into a TradingView chart ticker."""
    clean = symbol.strip().upper()
    if not clean:
        return "PEPPERSTONE:XAUUSD"
    if ":" in clean:
        return clean
    if use_alt and clean in TV_ALT_SYMBOL_MAP:
        return TV_ALT_SYMBOL_MAP[clean]
    if clean in TV_SYMBOL_MAP:
        return TV_SYMBOL_MAP[clean]
    return clean


def resolve_yahoo_symbol(symbol: str) -> str:
    """Map a watchlist symbol (including EXCHANGE:SYM) to a Yahoo Finance ticker."""
    clean = symbol.strip().upper()
    if ":" in clean:
        clean = clean.split(":", 1)[1]
    return YAHOO_SYMBOL_MAP.get(clean, clean or "GC=F")


def encode_tv_raw(text: str) -> str:
    """Frame a raw TradingView WebSocket payload with ``~m~<len>~m~``."""
    return f"~m~{len(text)}~m~{text}"


def encode_tv_packet(method: str, params: list[Any]) -> str:
    """Encode a TradingView JSON RPC packet with ``~m~<len>~m~`` framing."""
    body = json.dumps({"m": method, "p": params}, separators=(",", ":"))
    return encode_tv_raw(body)


def parse_tv_packets(raw: str) -> list[str]:
    """Split a TradingView WebSocket message into individual packet payloads."""
    packets: list[str] = []
    pos = 0
    total = len(raw)
    while pos < total:
        if not raw.startswith("~m~", pos):
            break
        len_start = pos + 3
        len_end = raw.find("~m~", len_start)
        if len_end == -1:
            break
        try:
            pkt_len = int(raw[len_start:len_end])
        except ValueError:
            break
        body_start = len_end + 3
        body_end = body_start + pkt_len
        if pkt_len < 0 or body_end > total:
            break
        packets.append(raw[body_start:body_end])
        pos = body_end
    return packets


def extract_candles_from_tv_message(msg: dict[str, Any]) -> list[Candle]:
    """Extract Candle objects from a ``timescale_update`` or ``du`` JSON payload."""
    method = str(msg.get("m", ""))
    if method not in ("timescale_update", "du"):
        return []
    params = msg.get("p")
    if not isinstance(params, list) or len(params) < 2 or not isinstance(params[1], dict):
        return []

    bars_by_ts: dict[float, Candle] = {}
    for series_obj in params[1].values():
        if not isinstance(series_obj, dict):
            continue
        series_rows = series_obj.get("s")
        if not isinstance(series_rows, list):
            continue
        for row in series_rows:
            if not isinstance(row, dict):
                continue
            vals = row.get("v")
            if not isinstance(vals, list) or len(vals) < 5:
                continue
            try:
                ts = float(vals[0])
                o = float(vals[1])
                h = float(vals[2])
                lo = float(vals[3])
                c = float(vals[4])
                vol = float(vals[5]) if len(vals) > 5 and vals[5] is not None else 0.0
            except (TypeError, ValueError):
                continue
            bars_by_ts[ts] = Candle(
                timestamp=ts, open=o, high=h, low=lo, close=c, volume=vol
            )

    return [bars_by_ts[k] for k in sorted(bars_by_ts)]


def aggregate_candles(candles: Sequence[Candle], bucket_seconds: int) -> list[Candle]:
    """Resample finer candles into fixed ``bucket_seconds`` OHLCV bars."""
    if bucket_seconds <= 0 or not candles:
        return list(candles)
    buckets: dict[int, list[Candle]] = {}
    for c in sorted(candles, key=lambda x: x.timestamp):
        bucket_key = int(c.timestamp // bucket_seconds) * bucket_seconds
        buckets.setdefault(bucket_key, []).append(c)

    out: list[Candle] = []
    for ts in sorted(buckets):
        grp = buckets[ts]
        out.append(
            Candle(
                timestamp=float(ts),
                open=grp[0].open,
                high=max(item.high for item in grp),
                low=min(item.low for item in grp),
                close=grp[-1].close,
                volume=sum(item.volume for item in grp),
            )
        )
    return out


def parse_yahoo_chart_payload(
    payload: dict[str, Any], timeframe: str = "1h"
) -> tuple[list[Candle], dict[str, float]]:
    """Parse Yahoo Finance ``/v8/finance/chart`` JSON into Candles and live tick."""
    chart = payload.get("chart")
    if not isinstance(chart, dict):
        raise ValueError("Invalid Yahoo Finance chart payload")
    error_obj = chart.get("error")
    if error_obj:
        desc = error_obj.get("description") if isinstance(error_obj, dict) else str(error_obj)
        raise RuntimeError(f"Yahoo Finance error: {desc}")

    results = chart.get("result")
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        raise ValueError("Yahoo Finance returned no chart results")

    entry = results[0]
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    timestamps = entry.get("timestamp") or []
    indicators = entry.get("indicators") if isinstance(entry.get("indicators"), dict) else {}
    quotes = indicators.get("quote") or []
    quote0 = quotes[0] if quotes and isinstance(quotes[0], dict) else {}

    opens = quote0.get("open") or []
    highs = quote0.get("high") or []
    lows = quote0.get("low") or []
    closes = quote0.get("close") or []
    volumes = quote0.get("volume") or []

    candles: list[Candle] = []
    for idx, ts in enumerate(timestamps):
        if ts is None:
            continue
        try:
            o = opens[idx] if idx < len(opens) else None
            h = highs[idx] if idx < len(highs) else None
            lo = lows[idx] if idx < len(lows) else None
            c = closes[idx] if idx < len(closes) else None
            v = volumes[idx] if idx < len(volumes) else 0.0
            if o is None or h is None or lo is None or c is None:
                continue
            candles.append(
                Candle(
                    timestamp=float(ts),
                    open=float(o),
                    high=float(h),
                    low=float(lo),
                    close=float(c),
                    volume=float(v or 0.0),
                )
            )
        except (TypeError, ValueError):
            continue

    _, _, bucket_s = YAHOO_INTERVAL_MAP.get(timeframe, ("60m", "1mo", 0))
    if bucket_s > 0 and candles:
        candles = aggregate_candles(candles, bucket_s)

    last_price = float(
        meta.get("regularMarketPrice")
        or (candles[-1].close if candles else 0.0)
        or 0.0
    )
    prev_close = float(
        meta.get("chartPreviousClose")
        or meta.get("previousClose")
        or (candles[0].open if candles else 0.0)
        or 0.0
    )
    change_pct = ((last_price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
    tick = {
        "bid": last_price,
        "ask": last_price,
        "change_pct": round(change_pct, 2),
    }
    return candles, tick


class TradingViewClient:
    """Async zero-auth live market data client (TradingView WS/Scanner + Yahoo fallback)."""

    def __init__(
        self,
        watchlist: Sequence[str] | None = None,
        timeout_s: float = 8.0,
        ws_fetch_fn: WsFetchFn | None = None,
        scanner_fetch_fn: ScannerFetchFn | None = None,
        yahoo_fetch_fn: YahooFetchFn | None = None,
        on_state_change: Callable[[str], Awaitable[None] | None] | None = None,
    ) -> None:
        self._watchlist: list[str] = normalize_watchlist(
            list(watchlist) if watchlist is not None else list(DEFAULT_WATCHLIST_SYMBOLS)
        )
        self.timeout_s = max(1.0, float(timeout_s))
        self._ws_fetch_fn = ws_fetch_fn
        self._scanner_fetch_fn = scanner_fetch_fn
        self._yahoo_fetch_fn = yahoo_fetch_fn
        self._on_state_change = on_state_change

        self._mode: str = "CONNECTING"
        self._connected: bool = False
        self._last_error: str = ""
        self._provider_detail: str = "TradingView Live"
        self._candles_cache: dict[tuple[str, str], list[Candle]] = {}
        self._ticks: dict[str, dict[str, float]] = {}
        self._resolved_scanner_tickers: dict[str, str] = {}

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def provider_detail(self) -> str:
        return self._provider_detail

    def set_watchlist(self, symbols: Any) -> list[str]:
        self._watchlist = normalize_watchlist(symbols)
        return list(self._watchlist)

    def get_watchlist_symbols(self) -> list[str]:
        return list(self._watchlist)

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

    async def _emit_change(self) -> None:
        if self._on_state_change is not None:
            res = self._on_state_change(self._mode)
            if asyncio.iscoroutine(res):
                await res

    async def fetch_candles_and_quotes(
        self, active_symbol: str, timeframe: str = "1h", count: int = 80
    ) -> bool:
        """Fetch live OHLCV candles (TradingView WS -> Yahoo fallback) and watchlist quotes."""
        clean_sym = active_symbol.strip().upper() or self._watchlist[0]
        allowed_tfs = get_timeframes_for_symbol(clean_sym)
        tf = timeframe if timeframe in allowed_tfs else allowed_tfs[0]

        candles: list[Candle] = []
        yahoo_tick: dict[str, float] | None = None
        tv_err: str = ""
        yahoo_err: str = ""
        used_yahoo = False

        # 1. Primary: TradingView public WebSocket
        try:
            candles = await self._fetch_tv_ws_with_retry(clean_sym, tf, count)
            if not candles:
                tv_err = f"TradingView returned 0 bars for {clean_sym} ({tf})"
        except Exception as exc:
            tv_err = str(exc)
            logger.debug("TradingView WS failed for %s (%s): %s", clean_sym, tf, exc)

        # 2. Secondary fallback: Yahoo Finance public chart API
        if not candles:
            try:
                candles, yahoo_tick = await self._fetch_yahoo_candles(clean_sym, tf)
                if candles:
                    used_yahoo = True
                else:
                    yahoo_err = f"Yahoo Finance returned 0 bars for {clean_sym} ({tf})"
            except Exception as exc:
                yahoo_err = str(exc)
                logger.debug("Yahoo Finance fallback failed for %s (%s): %s", clean_sym, tf, exc)

        if not candles:
            self._candles_cache.pop((clean_sym, tf), None)
            self._connected = False
            self._mode = "CONNECTION_ERROR"
            reasons = [r for r in (tv_err, yahoo_err) if r]
            self._last_error = " | ".join(reasons) or f"No market data available for {clean_sym}"
            await self._emit_change()
            return False

        self._candles_cache[(clean_sym, tf)] = candles

        # 3. Live watchlist quotes via TradingView Scanner REST
        quotes: dict[str, dict[str, float]] = {}
        try:
            quotes = await self._fetch_tv_scanner_quotes(self._watchlist)
        except Exception as exc:
            logger.debug("TradingView Scanner quote fetch failed: %s", exc)

        for sym, q in quotes.items():
            self._ticks[sym] = q

        if yahoo_tick is not None and clean_sym not in quotes:
            self._ticks[clean_sym] = yahoo_tick
        elif clean_sym not in self._ticks and candles:
            last_close = candles[-1].close
            first_open = candles[0].open
            chg = ((last_close - first_open) / first_open * 100.0) if first_open > 0 else 0.0
            self._ticks[clean_sym] = {
                "bid": last_close,
                "ask": last_close,
                "change_pct": round(chg, 2),
            }

        self._connected = True
        self._last_error = ""
        if used_yahoo:
            self._mode = "YAHOO_FALLBACK"
            self._provider_detail = f"Yahoo Finance fallback ({resolve_yahoo_symbol(clean_sym)})"
        else:
            self._mode = "TRADINGVIEW"
            self._provider_detail = f"TradingView Live ({resolve_tradingview_symbol(clean_sym)})"
        await self._emit_change()
        return True

    async def _fetch_tv_ws_with_retry(
        self, symbol: str, timeframe: str, count: int
    ) -> list[Candle]:
        if self._ws_fetch_fn is not None:
            return await self._ws_fetch_fn(symbol, timeframe, count)

        tv_sym = resolve_tradingview_symbol(symbol, use_alt=False)
        try:
            bars = await self._fetch_tv_ws_once(tv_sym, timeframe, count)
            if bars:
                return bars
        except Exception as primary_exc:
            alt_sym = resolve_tradingview_symbol(symbol, use_alt=True)
            if alt_sym != tv_sym:
                return await self._fetch_tv_ws_once(alt_sym, timeframe, count)
            raise primary_exc
        return []

    async def _fetch_tv_ws_once(
        self, tv_symbol: str, timeframe: str, count: int
    ) -> list[Candle]:
        tv_interval = TV_INTERVAL_MAP.get(timeframe, "60")
        chart_session = f"cs_{uuid.uuid4().hex[:12]}"
        headers = {
            "Origin": TV_ORIGIN,
            "User-Agent": DEFAULT_USER_AGENT,
        }
        timeout = aiohttp.ClientTimeout(total=self.timeout_s)
        bars_by_ts: dict[float, Candle] = {}

        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.ws_connect(TV_WS_URL) as ws:
                init_packets = [
                    encode_tv_packet("set_auth_token", ["unauthorized_user_token"]),
                    encode_tv_packet("chart_create_session", [chart_session, ""]),
                    encode_tv_packet("switch_timezone", [chart_session, "Etc/UTC"]),
                    encode_tv_packet(
                        "resolve_symbol",
                        [
                            chart_session,
                            "sds_sym_1",
                            "="
                            + json.dumps(
                                {"symbol": tv_symbol, "adjustment": "splits"},
                                separators=(",", ":"),
                            ),
                        ],
                    ),
                    encode_tv_packet(
                        "create_series",
                        [chart_session, "sds_1", "s1", "sds_sym_1", tv_interval, int(count)],
                    ),
                ]
                for pkt in init_packets:
                    await ws.send_str(pkt)

                deadline = asyncio.get_running_loop().time() + self.timeout_s
                while True:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        break
                    msg = await ws.receive(timeout=remaining)
                    if msg.type == aiohttp.WSMsgType.TEXT:
                        completed = False
                        for payload in parse_tv_packets(msg.data):
                            if payload.startswith("~h~"):
                                await ws.send_str(encode_tv_raw(payload))
                                continue
                            try:
                                parsed = json.loads(payload)
                            except json.JSONDecodeError:
                                continue
                            if not isinstance(parsed, dict):
                                continue
                            method = str(parsed.get("m", ""))
                            if method in ("symbol_error", "series_error", "critical_error", "protocol_error"):
                                raise RuntimeError(f"TradingView {method} for {tv_symbol}: {parsed.get('p')}")
                            for bar in extract_candles_from_tv_message(parsed):
                                bars_by_ts[bar.timestamp] = bar
                            if method == "series_completed":
                                completed = True
                        if completed and bars_by_ts:
                            break
                    elif msg.type in (
                        aiohttp.WSMsgType.CLOSE,
                        aiohttp.WSMsgType.CLOSED,
                        aiohttp.WSMsgType.ERROR,
                    ):
                        break

        return [bars_by_ts[k] for k in sorted(bars_by_ts)]

    async def _fetch_tv_scanner_quotes(
        self, symbols: Sequence[str]
    ) -> dict[str, dict[str, float]]:
        if self._scanner_fetch_fn is not None:
            return await self._scanner_fetch_fn(symbols)

        headers = {
            "Origin": TV_ORIGIN,
            "Referer": f"{TV_ORIGIN}/",
            "User-Agent": DEFAULT_USER_AGENT,
        }
        timeout = aiohttp.ClientTimeout(total=self.timeout_s)

        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            ticker_to_symbol: dict[str, str] = {}
            for sym in symbols:
                clean = sym.strip().upper()
                if not clean:
                    continue
                if ":" in clean or clean in TV_SYMBOL_MAP:
                    tv_ticker = resolve_tradingview_symbol(clean)
                else:
                    tv_ticker = await self._lookup_scanner_ticker(session, clean)
                if tv_ticker and ":" in tv_ticker:
                    ticker_to_symbol[tv_ticker] = clean

            if not ticker_to_symbol:
                return {}

            body = {
                "symbols": {"tickers": list(ticker_to_symbol.keys()), "query": {"types": []}},
                "columns": ["close", "change", "bid", "ask"],
            }
            async with session.post(TV_SCANNER_URL, json=body) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"TradingView scanner HTTP {resp.status}")
                payload = await resp.json()

        out: dict[str, dict[str, float]] = {}
        for row in payload.get("data", []):
            if not isinstance(row, dict):
                continue
            ticker = str(row.get("s", "")).upper()
            orig_sym = ticker_to_symbol.get(ticker)
            cols = row.get("d")
            if not orig_sym or not isinstance(cols, list) or len(cols) < 2:
                continue
            try:
                close_p = float(cols[0] or 0.0)
                chg_pct = float(cols[1] or 0.0)
                bid_p = float(cols[2]) if len(cols) > 2 and cols[2] is not None else close_p
                ask_p = float(cols[3]) if len(cols) > 3 and cols[3] is not None else close_p
                if bid_p <= 0:
                    bid_p = close_p
                if ask_p <= 0:
                    ask_p = close_p
                if close_p > 0 or bid_p > 0:
                    out[orig_sym] = {
                        "bid": bid_p,
                        "ask": ask_p,
                        "change_pct": round(chg_pct, 2),
                    }
            except (TypeError, ValueError):
                continue
        return out

    async def _lookup_scanner_ticker(
        self, session: aiohttp.ClientSession, symbol: str
    ) -> str:
        if symbol in self._resolved_scanner_tickers:
            return self._resolved_scanner_tickers[symbol]
        params = {"text": symbol, "hl": "1", "lang": "en", "domain": "production"}
        try:
            async with session.get(TV_SYMBOL_SEARCH_URL, params=params) as resp:
                if resp.status != 200:
                    return ""
                data = await resp.json()
            rows = data.get("symbols", data) if isinstance(data, dict) else data
            if isinstance(rows, list):
                for item in rows:
                    if not isinstance(item, dict):
                        continue
                    exch = str(item.get("exchange", "")).strip().upper()
                    sym = str(item.get("symbol", "")).strip().upper()
                    if exch and sym:
                        resolved = f"{exch}:{sym}"
                        self._resolved_scanner_tickers[symbol] = resolved
                        return resolved
        except Exception as exc:
            logger.debug("TradingView symbol search failed for %s: %s", symbol, exc)
        return ""

    async def _fetch_yahoo_candles(
        self, symbol: str, timeframe: str
    ) -> tuple[list[Candle], dict[str, float]]:
        if self._yahoo_fetch_fn is not None:
            return await self._yahoo_fetch_fn(symbol, timeframe)

        ticker = resolve_yahoo_symbol(symbol)
        yf_interval, yf_range, _ = YAHOO_INTERVAL_MAP.get(timeframe, ("60m", "1mo", 0))
        url = YAHOO_CHART_URL.format(ticker=ticker)
        headers = {"User-Agent": DEFAULT_USER_AGENT}
        timeout = aiohttp.ClientTimeout(total=self.timeout_s)

        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get(
                url, params={"interval": yf_interval, "range": yf_range}
            ) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"Yahoo Finance HTTP {resp.status} for {ticker}")
                payload = await resp.json()

        return parse_yahoo_chart_payload(payload, timeframe=timeframe)
