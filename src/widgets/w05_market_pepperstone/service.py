"""Widget 05 (Market Graphs & Portfolio) service and PySide6 QObject bridge."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from core.daemon.plugin_api import BaseWidgetService
from widgets.w05_market_pepperstone.ctrader_client import (
    CTraderClient,
    get_timeframes_for_symbol,
)
from widgets.w05_market_pepperstone.setup_radar import analyze_candles
from widgets.w05_market_pepperstone.trade_journal import (
    MOOD_OPTIONS,
    SETUP_OPTIONS,
    TradeJournalStore,
)
from widgets.w05_market_pepperstone.tradingview_client import (
    DEFAULT_WATCHLIST_SYMBOLS,
    TradingViewClient,
    normalize_watchlist,
)
from widgets.w05_market_pepperstone.tradingview_launcher import (
    LaunchResult,
    RunCommandFn,
    SpawnCommandFn,
    WhichFn,
    launch_tradingview,
)

if TYPE_CHECKING:
    from core.daemon.daemon import CoreDaemon

logger = logging.getLogger(__name__)

SPATIAL_TRIGGER_EXPANDED = "05_market_portfolio:expanded"
SPATIAL_TRIGGER_W2 = "05_market_portfolio:W2"


def _normalize_data_source(raw: Any) -> str:
    val = str(raw or "tradingview").strip().lower()
    if val in ("ctrader", "pepperstone", "pepperstone_ctrader"):
        return "ctrader"
    if val == "auto":
        return "auto"
    return "tradingview"


class MarketService(QObject):
    """PySide6 QObject bridge exposed to ``MarketWidget.qml`` as ``MarketService``."""

    marketChanged = Signal()
    candlesChanged = Signal()
    positionsChanged = Signal()
    layoutChanged = Signal()
    stateChanged = Signal()
    radarChanged = Signal()
    journalChanged = Signal()

    def __init__(self, owner: "MarketWidgetService", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._owner = owner
        self._active_symbol: str = DEFAULT_WATCHLIST_SYMBOLS[0]
        self._active_timeframe: str = "1h"
        self._available_timeframes: list[str] = get_timeframes_for_symbol(self._active_symbol)
        self._chart_mode: str = "Candles"
        self._visible_bar_count: int = 48

        self._symbols: list[dict[str, Any]] = []
        self._candles: list[dict[str, Any]] = []
        self._positions: list[dict[str, Any]] = []
        self._account: dict[str, Any] = {}
        self._bid: float = 0.0
        self._ask: float = 0.0

        self._is_expanded: bool = False
        self._mitosis_open: bool = False
        self._is_compact: bool = False
        self._data_source: str = "tradingview"
        self._connection_mode: str = "CONNECTING"
        self._status_message: str = "Connecting to TradingView..."
        self._last_launch_tier: str = ""

        # Confluence Setup Radar & Native Trade Journal state
        self._show_sr_zones: bool = True
        self._active_setup: dict[str, Any] = analyze_candles(self._active_symbol, self._active_timeframe, [])
        self._radar_cache: dict[str, dict[str, Any]] = {}
        self._journal_stats: dict[str, Any] = {}
        self._journal_trades: list[dict[str, Any]] = []
        self._journal_settings: dict[str, Any] = {}
        self._journal_draft: dict[str, Any] = {}
        self._journal_status: str = ""

    def _schedule(self, coro: Any) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(coro)
        except RuntimeError:
            if asyncio.iscoroutine(coro):
                coro.close()

    @Property(str, notify=marketChanged)
    def activeSymbol(self) -> str:  # noqa: N802
        return self._active_symbol

    @Property(str, notify=marketChanged)
    def activeTimeframe(self) -> str:  # noqa: N802
        return self._active_timeframe

    @Property("QVariantList", notify=marketChanged)
    def availableTimeframes(self) -> list[str]:  # noqa: N802
        return list(self._available_timeframes)

    @Property("QVariantList", notify=marketChanged)
    def symbols(self) -> list[dict[str, Any]]:
        return list(self._symbols)

    @Property(str, notify=candlesChanged)
    def chartMode(self) -> str:  # noqa: N802
        return self._chart_mode

    @Property("QVariantList", notify=candlesChanged)
    def candles(self) -> list[dict[str, Any]]:
        return list(self._candles)

    @Property(int, notify=candlesChanged)
    def visibleBarCount(self) -> int:  # noqa: N802
        return self._visible_bar_count

    @Property(float, notify=marketChanged)
    def bidPrice(self) -> float:  # noqa: N802
        return self._bid

    @Property(float, notify=marketChanged)
    def askPrice(self) -> float:  # noqa: N802
        return self._ask

    @Property(str, notify=marketChanged)
    def bidText(self) -> str:  # noqa: N802
        return self._format_price(self._bid) if self._bid > 0 else "--"

    @Property(str, notify=marketChanged)
    def askText(self) -> str:  # noqa: N802
        return self._format_price(self._ask) if self._ask > 0 else "--"

    @Property(str, notify=marketChanged)
    def spreadText(self) -> str:  # noqa: N802
        if self._bid <= 0 or self._ask <= 0:
            return "--"
        diff = max(0.0, self._ask - self._bid)
        if self._bid > 500:
            return f"{diff:.2f}"
        if self._bid > 10:
            return f"{diff:.3f}"
        return f"{diff:.5f}"

    @Property("QVariantList", notify=positionsChanged)
    def positions(self) -> list[dict[str, Any]]:
        return list(self._positions)

    @Property("QVariantMap", notify=positionsChanged)
    def accountSummary(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._account)

    @Property(float, notify=positionsChanged)
    def totalUnrealizedPnl(self) -> float:  # noqa: N802
        return float(self._account.get("unrealized_pnl", 0.0))

    @Property(str, notify=positionsChanged)
    def totalUnrealizedPnlText(self) -> str:  # noqa: N802
        if not self._account.get("account_id"):
            return "--"
        pnl = self.totalUnrealizedPnl
        ccy = str(self._account.get("currency", "EUR"))
        sign = "+" if pnl >= 0 else ""
        return f"{sign}{pnl:.2f} {ccy}"

    @Property(str, notify=positionsChanged)
    def equityText(self) -> str:  # noqa: N802
        if not self._account.get("account_id"):
            return "--"
        eq = float(self._account.get("equity", 0.0))
        ccy = str(self._account.get("currency", "EUR"))
        return f"{eq:,.2f} {ccy}"

    @Property(str, notify=positionsChanged)
    def marginLevelText(self) -> str:  # noqa: N802
        if not self._account.get("account_id"):
            return "--"
        lvl = float(self._account.get("margin_level_pct", 0.0))
        return f"{lvl:.1f}%"

    @Property(bool, notify=layoutChanged)
    def isExpanded(self) -> bool:  # noqa: N802
        return self._is_expanded

    @Property(bool, notify=layoutChanged)
    def mitosisOpen(self) -> bool:  # noqa: N802
        return self._mitosis_open

    @Property(bool, notify=layoutChanged)
    def isCompact(self) -> bool:  # noqa: N802
        return self._is_compact

    @Property(str, notify=stateChanged)
    def dataSource(self) -> str:  # noqa: N802
        return self._data_source

    @Property(str, notify=stateChanged)
    def connectionMode(self) -> str:  # noqa: N802
        return self._connection_mode

    @Property(str, notify=stateChanged)
    def statusMessage(self) -> str:  # noqa: N802
        return self._status_message

    @Property(str, notify=stateChanged)
    def lastLaunchTier(self) -> str:  # noqa: N802
        return self._last_launch_tier

    # -- Setup Radar & Trade Journal Properties ----------------------------

    @Property(bool, notify=radarChanged)
    def showSrZones(self) -> bool:  # noqa: N802
        return self._show_sr_zones

    @Property("QVariantMap", notify=radarChanged)
    def activeSetup(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._active_setup)

    @Property("QVariantMap", notify=journalChanged)
    def journalStats(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._journal_stats)

    @Property("QVariantList", notify=journalChanged)
    def journalTrades(self) -> list[dict[str, Any]]:  # noqa: N802
        return list(self._journal_trades)

    @Property("QVariantMap", notify=journalChanged)
    def journalSettings(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._journal_settings)

    @Property("QVariantMap", notify=journalChanged)
    def journalDraft(self) -> dict[str, Any]:  # noqa: N802
        return dict(self._journal_draft)

    @Property(str, notify=journalChanged)
    def journalStatus(self) -> str:  # noqa: N802
        return self._journal_status

    @Property("QVariantList", constant=True)
    def setupOptions(self) -> list[str]:  # noqa: N802
        return list(SETUP_OPTIONS)

    @Property("QVariantList", constant=True)
    def moodOptions(self) -> list[str]:  # noqa: N802
        return list(MOOD_OPTIONS)

    def _collect_live_quotes(self) -> dict[str, dict[str, float]]:
        quotes: dict[str, dict[str, float]] = {}
        for row in self._symbols:
            sym = str(row.get("symbol", "")).strip()
            if not sym:
                continue
            quotes[sym] = {
                "bid": float(row.get("bid", 0.0) or 0.0),
                "ask": float(row.get("ask", 0.0) or 0.0),
            }
        if self._active_symbol and (self._bid > 0 or self._ask > 0):
            quotes[self._active_symbol] = {"bid": self._bid, "ask": self._ask}
        return quotes

    def refresh_journal_view(self, status_msg: str | None = None) -> None:
        quotes = self._collect_live_quotes()
        self._journal_stats = self._owner.journal.compute_stats(live_quotes=quotes)
        self._journal_trades = self._owner.journal.get_decorated_trades(live_quotes=quotes)
        self._journal_settings = self._owner.journal.get_settings()
        if status_msg is not None:
            self._journal_status = status_msg
        self.journalChanged.emit()

    def _format_price(self, val: float) -> str:
        if val >= 1000:
            return f"{val:.2f}"
        if val >= 50:
            return f"{val:.3f}"
        return f"{val:.5f}"

    def set_active_symbol_state(self, symbol: str) -> None:
        clean = symbol.strip().upper()
        if not clean:
            return
        self._active_symbol = clean
        tfs = get_timeframes_for_symbol(clean)
        self._available_timeframes = tfs
        if self._active_timeframe not in tfs:
            self._active_timeframe = tfs[0]

    def apply_snapshot(
        self,
        symbols: list[dict[str, Any]],
        tick: dict[str, float],
        candles: list[dict[str, Any]],
        positions: list[dict[str, Any]],
        account: dict[str, Any],
        mode: str,
        *,
        data_source: str = "tradingview",
        status_message: str = "",
    ) -> None:
        # Compute Confluence Setup Radar on active candles and decorate watchlist badges
        setup = analyze_candles(self._active_symbol, self._active_timeframe, candles)
        self._active_setup = setup
        if setup.get("has_data"):
            badge_entry = {
                "badge": str(setup.get("badge", "")),
                "tone": str(setup.get("badge_tone", "neutral")),
                "score": int(setup.get("score", 0)),
            }
            self._radar_cache[self._active_symbol] = badge_entry
            if ":" in self._active_symbol:
                self._radar_cache[self._active_symbol.split(":", 1)[1]] = badge_entry

        decorated_symbols: list[dict[str, Any]] = []
        for item in symbols:
            row = dict(item)
            sym_key = str(row.get("symbol", "")).strip().upper()
            base_key = sym_key.split(":", 1)[1] if ":" in sym_key else sym_key
            cached = self._radar_cache.get(sym_key) or self._radar_cache.get(base_key) or {}
            row["radar_badge"] = str(cached.get("badge", ""))
            row["radar_tone"] = str(cached.get("tone", "neutral"))
            row["radar_score"] = int(cached.get("score", 0))
            decorated_symbols.append(row)

        self._symbols = decorated_symbols
        self._bid = float(tick.get("bid", 0.0))
        self._ask = float(tick.get("ask", 0.0))
        self._candles = candles
        self._positions = positions
        self._account = account
        self._data_source = data_source
        self._connection_mode = mode
        if status_message:
            self._status_message = status_message
        elif mode == "LIVE":
            self._status_message = "Pepperstone cTrader LIVE"
        elif mode in ("TRADINGVIEW", "YAHOO_FALLBACK"):
            self._status_message = "TradingView Live"
        elif mode == "SETUP_REQUIRED":
            self._status_message = "Configure Pepperstone cTrader in Settings or switch to TradingView"
        elif mode == "CONNECTION_ERROR":
            self._status_message = "Unable to connect to market data provider"
        else:
            self._status_message = "Connecting to market data..."
        self.marketChanged.emit()
        self.candlesChanged.emit()
        self.positionsChanged.emit()
        self.stateChanged.emit()
        self.radarChanged.emit()
        self.refresh_journal_view()

    def set_compact_state(self, compact: bool) -> None:
        norm = bool(compact)
        if self._is_compact != norm:
            self._is_compact = norm
            if norm and (self._is_expanded or self._mitosis_open):
                self._is_expanded = False
                self._mitosis_open = False
                self._schedule(self._owner.set_expanded(False))
                self._schedule(self._owner.set_mitosis_open(False))
            self.layoutChanged.emit()

    def update_layout_flags(self, expanded: bool, mitosis_open: bool) -> None:
        exp = bool(expanded)
        mit = bool(mitosis_open)
        if self._is_expanded != exp or self._mitosis_open != mit:
            self._is_expanded = exp
            self._mitosis_open = mit
            self.layoutChanged.emit()

    @Slot(str)
    def selectSymbol(self, symbol: str) -> None:  # noqa: N802
        clean = symbol.strip().upper()
        if not clean:
            return
        self.set_active_symbol_state(clean)
        self._owner.on_selection_changed()

    @Slot(int)
    def cycleSymbol(self, delta: int) -> None:  # noqa: N802
        names = [str(s.get("symbol", "")) for s in self._symbols if s.get("symbol")]
        if not names:
            return
        idx = names.index(self._active_symbol) if self._active_symbol in names else 0
        next_idx = (idx + int(delta)) % len(names)
        self.selectSymbol(names[next_idx])

    @Slot(str)
    def selectTimeframe(self, timeframe: str) -> None:  # noqa: N802
        tf = timeframe.strip().lower()
        if tf in self._available_timeframes and self._active_timeframe != tf:
            self._active_timeframe = tf
            self._owner.on_selection_changed()

    @Slot(str)
    def setChartMode(self, mode: str) -> None:  # noqa: N802
        norm = "Heikin-Ashi" if mode.lower().startswith("heikin") else "Candles"
        if self._chart_mode != norm:
            self._chart_mode = norm
            self._owner.sync_from_client()

    @Slot()
    def toggleChartMode(self) -> None:  # noqa: N802
        self.setChartMode("Heikin-Ashi" if self._chart_mode == "Candles" else "Candles")

    @Slot(int)
    def zoomChart(self, delta: int) -> None:  # noqa: N802
        # WheelUp (delta > 0) zooms IN -> fewer bars; WheelDown (delta < 0) zooms OUT -> more bars
        step = -4 if delta > 0 else 4
        new_count = max(16, min(80, self._visible_bar_count + step))
        if new_count != self._visible_bar_count:
            self._visible_bar_count = new_count
            self.candlesChanged.emit()

    @Slot()
    def toggleGraphExpand(self) -> None:  # noqa: N802
        self.setGraphExpanded(not (self._is_expanded and self._mitosis_open))

    @Slot(bool)
    def setGraphExpanded(self, expanded: bool) -> None:  # noqa: N802
        target = bool(expanded)
        if target and self._is_compact:
            self._is_compact = False
        self.update_layout_flags(target, target)
        self._schedule(self._owner.set_graph_expanded(target))

    @Slot(bool)
    def setMitosisOpen(self, openState: bool) -> None:  # noqa: N802
        target = bool(openState)
        if target and self._is_compact:
            self._is_compact = False
        self.update_layout_flags(self._is_expanded, target)
        self._schedule(self._owner.set_mitosis_open(target))

    @Slot()
    def toggleMitosis(self) -> None:  # noqa: N802
        self.setMitosisOpen(not self._mitosis_open)

    @Slot(bool)
    def setCompact(self, compact: bool) -> None:  # noqa: N802
        self.set_compact_state(bool(compact))

    @Slot()
    def launchTradingView(self) -> None:  # noqa: N802
        res = self._owner.launch_tradingview()
        self._last_launch_tier = res.tier
        self.stateChanged.emit()

    @Slot()
    def refresh(self) -> None:
        self._owner.sync_from_client()
        self._schedule(self._owner.refresh_now())

    @Slot()
    def toggleSrZones(self) -> None:  # noqa: N802
        self._show_sr_zones = not self._show_sr_zones
        self.radarChanged.emit()

    @Slot()
    def planTradeFromSetup(self) -> None:  # noqa: N802
        s = self._active_setup
        direction = int(s.get("direction", 1)) or 1
        entry = float(s.get("entry", 0.0)) or self._bid
        stop = float(s.get("stop_loss", 0.0))
        target = float(s.get("target_2r", 0.0))
        passed = [c["label"] for c in s.get("checklist", []) if c.get("passed")]
        why_note = "; ".join(passed[:3]) if passed else str(s.get("summary", ""))
        self._journal_draft = {
            "pair": self._active_symbol,
            "dir": direction,
            "entry": str(round(entry, 5)) if entry > 0 else "",
            "stop": str(round(stop, 5)) if stop > 0 else "",
            "target": str(round(target, 5)) if target > 0 else "",
            "setup": str(s.get("journal_setup_hint", "Breakout")),
            "conf": max(1, min(5, int(s.get("score", 3)) or 3)),
            "mood": "Calm",
            "why": why_note,
            "plan": True,
        }
        self._journal_status = f"Prefilled {self._active_symbol} plan from Setup Radar"
        self.journalChanged.emit()

    @Slot(str, int, str, str, str, str, str, int, str, str, str, bool)
    def saveJournalTrade(
        self,
        pair: str,
        direction: int,
        entry_str: str,
        stop_str: str,
        target_str: str,
        exit_str: str,
        setup: str,
        conf: int,
        mood: str,
        why: str,
        lesson: str,
        followed_rules: bool,
    ) -> None:  # noqa: N802
        ok, msg, _trade = self._owner.journal.add_trade(
            {
                "pair": pair or self._active_symbol,
                "dir": direction,
                "entry": entry_str,
                "stop": stop_str,
                "target": target_str,
                "exit": exit_str,
                "setup": setup,
                "conf": conf,
                "mood": mood,
                "why": why,
                "lesson": lesson,
                "plan": followed_rules,
            }
        )
        if ok:
            self._journal_draft = {}
        self.refresh_journal_view(status_msg=msg)

    @Slot("qlonglong", str, str)
    def closeJournalTrade(self, trade_id: int, exit_price_str: str, lesson: str = "") -> None:  # noqa: N802
        try:
            ep = float(exit_price_str)
        except (TypeError, ValueError):
            self.refresh_journal_view(status_msg="Enter a valid exit price")
            return
        _ok, msg = self._owner.journal.close_trade(int(trade_id), ep, lesson=lesson)
        self.refresh_journal_view(status_msg=msg)

    @Slot("qlonglong")
    def closeJournalTradeAtMarket(self, trade_id: int) -> None:  # noqa: N802
        target_trade = next(
            (t for t in self._journal_trades if int(t.get("id", 0)) == int(trade_id)),
            None,
        )
        if target_trade is None:
            return
        price = float(target_trade.get("live_price", 0.0) or 0.0)
        if price <= 0 and str(target_trade.get("pair", "")).replace("/", "") == self._active_symbol.replace("/", ""):
            price = self._bid if int(target_trade.get("dir", 1)) > 0 else self._ask
        if price <= 0:
            self.refresh_journal_view(status_msg="Live quote unavailable - enter exit price manually")
            return
        _ok, msg = self._owner.journal.close_trade(int(trade_id), price)
        self.refresh_journal_view(status_msg=msg)

    @Slot("qlonglong")
    def deleteJournalTrade(self, trade_id: int) -> None:  # noqa: N802
        removed = self._owner.journal.delete_trade(int(trade_id))
        self.refresh_journal_view(
            status_msg="Trade deleted" if removed else "Trade not found"
        )

    @Slot(str, str, str)
    def updateJournalSettings(
        self, start_str: str, risk_str: str, currency: str = "EUR"
    ) -> None:  # noqa: N802
        try:
            start_v = float(start_str)
        except (TypeError, ValueError):
            start_v = None
        try:
            risk_v = float(risk_str)
        except (TypeError, ValueError):
            risk_v = None
        self._owner.journal.update_settings(start=start_v, risk=risk_v, currency=currency)
        self.refresh_journal_view(status_msg="Paper account settings updated")

    @Slot()
    def exportJournalJson(self) -> None:  # noqa: N802
        out = self._owner.journal.export_json_file()
        self.refresh_journal_view(status_msg=f"Exported JSON: {out.name}")

    @Slot()
    def exportJournalCsv(self) -> None:  # noqa: N802
        out = self._owner.journal.export_csv_file()
        self.refresh_journal_view(status_msg=f"Exported CSV: {out.name}")

    @Slot(str)
    def importJournalJson(self, raw_or_path: str) -> None:  # noqa: N802
        _ok, msg, _cnt = self._owner.journal.import_json(raw_or_path)
        self.refresh_journal_view(status_msg=msg)


class MarketWidgetService(BaseWidgetService):
    """Widget 05 service managing TradingView live feed, Pepperstone cTrader & SpatialManager."""

    WIDGET_ID = "05_market_portfolio"

    def __init__(
        self,
        daemon: "CoreDaemon",
        client: CTraderClient | None = None,
        tv_client: TradingViewClient | None = None,
        tv_run_cmd: RunCommandFn | None = None,
        tv_spawn_cmd: SpawnCommandFn | None = None,
        tv_which_fn: WhichFn | None = None,
        poll_interval_s: float = 15.0,
        journal_path: Path | None = None,
    ) -> None:
        super().__init__(self.WIDGET_ID, daemon)
        self.journal = TradeJournalStore(path=journal_path)
        self.client = client or CTraderClient(
            secrets_vault=daemon.secrets_vault,
            on_state_change=self._on_client_state_change,
        )
        self.tv_client = tv_client or TradingViewClient(
            on_state_change=self._on_tv_state_change,
        )
        self._tv_run_cmd = tv_run_cmd
        self._tv_spawn_cmd = tv_spawn_cmd
        self._tv_which_fn = tv_which_fn
        self._poll_interval_s = max(0.05, float(poll_interval_s))

        self.bridge = MarketService(self)
        self.bridge.refresh_journal_view()
        self._configured_data_source: str = "tradingview"
        self._active_provider: str = "tradingview"
        self._is_expanded: bool = False
        self._mitosis_open: bool = False
        self._unsubscribers: list[Callable[[], None]] = []
        self._tick_task: asyncio.Task[None] | None = None
        self._refresh_lock = asyncio.Lock()
        self._started: bool = False

        self._apply_market_config_sync(getattr(daemon, "config", {}))

    def get_qml_context_objects(self) -> dict[str, Any]:
        return {"MarketService": self.bridge}

    @property
    def active_provider(self) -> str:
        return self._active_provider

    def _resolve_provider(self) -> str:
        if self._configured_data_source == "ctrader":
            return "ctrader"
        if self._configured_data_source == "auto":
            return "ctrader" if self.client.credentials is not None else "tradingview"
        return "tradingview"

    def _apply_market_config_sync(self, cfg: dict[str, Any] | None) -> None:
        market_cfg = cfg.get("market", {}) if isinstance(cfg, dict) else {}
        if not isinstance(market_cfg, dict):
            market_cfg = {}

        self._configured_data_source = _normalize_data_source(market_cfg.get("data_source"))
        watchlist = normalize_watchlist(market_cfg.get("watchlist"))
        self.tv_client.set_watchlist(watchlist)
        self.client.set_watchlist(watchlist)

        if self.bridge.activeSymbol not in watchlist:
            self.bridge.set_active_symbol_state(watchlist[0])

        self._active_provider = self._resolve_provider()

    async def apply_config(self, cfg: dict[str, Any] | None) -> None:
        prev_provider = self._active_provider
        self._apply_market_config_sync(cfg)

        if self._active_provider == "ctrader":
            await self.client.load_credentials()
            self._active_provider = self._resolve_provider()

        if self._started and prev_provider != self._active_provider:
            if self._active_provider == "ctrader":
                await self.client.start()
            else:
                await self.client.stop()

        self.sync_from_client()
        if self._started:
            await self.refresh_now()
            await self._push_ipc_state()

    async def start(self) -> None:
        self._started = True
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("layout_cmd", self._handle_layout_cmd)
        )
        self._unsubscribers.append(
            self.daemon.ipc_bus.subscribe("config_updated", self._handle_config_updated)
        )

        await self.client.load_credentials()
        self._apply_market_config_sync(getattr(self.daemon, "config", {}))

        if self._active_provider == "ctrader":
            await self.client.start()
            self.sync_from_client()
        else:
            self.sync_from_client()
            await self.refresh_now()

        await self._push_ipc_state()
        self._tick_task = asyncio.create_task(self._poll_loop())

    async def stop(self) -> None:
        self._started = False
        if self._tick_task is not None:
            self._tick_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._tick_task
            self._tick_task = None

        for unsub in self._unsubscribers:
            with contextlib.suppress(Exception):
                unsub()
        self._unsubscribers.clear()

        if self._mitosis_open:
            await self.set_mitosis_open(False)
        if self._is_expanded:
            await self.set_expanded(False)

        await self.client.stop()

    async def _poll_loop(self) -> None:
        while True:
            await asyncio.sleep(self._poll_interval_s)
            await self.refresh_now()
            await self._push_ipc_state()

    async def refresh_now(self) -> bool:
        async with self._refresh_lock:
            sym = self.bridge.activeSymbol
            tf = self.bridge.activeTimeframe
            if self._active_provider == "ctrader":
                if self.client.is_connected:
                    with contextlib.suppress(Exception):
                        await self.client.request_trendbars(sym, tf)
                self.sync_from_client()
                return self.client.is_connected

            ok = await self.tv_client.fetch_candles_and_quotes(sym, tf)
            self.sync_from_client()
            return ok

    def on_selection_changed(self) -> None:
        self.sync_from_client()
        self.bridge._schedule(self.refresh_now())

    def _on_client_state_change(self, _mode: str) -> None:
        if self._active_provider == "ctrader":
            self.sync_from_client()

    def _on_tv_state_change(self, _mode: str) -> None:
        if self._active_provider == "tradingview":
            self.sync_from_client()

    def sync_from_client(self) -> None:
        sym = self.bridge.activeSymbol
        tf = self.bridge.activeTimeframe
        mode = self.bridge.chartMode

        if self._active_provider == "ctrader":
            candles = self.client.get_candles(sym, tf, chart_mode=mode)
            c_mode = self.client.mode
            status_msg = ""
            if c_mode == "SETUP_REQUIRED":
                candles = []
                status_msg = (
                    "Pepperstone cTrader keys missing. Add credentials in Settings "
                    "or switch market data source to TradingView."
                )
            elif not self.client.is_connected and not candles:
                c_mode = "CONNECTION_ERROR"
                status_msg = (
                    self.client.last_error
                    or "Unable to connect to Pepperstone cTrader API."
                )
            elif c_mode == "LIVE":
                status_msg = "Pepperstone cTrader LIVE"
            elif c_mode == "CONNECTING":
                status_msg = "Connecting to Pepperstone cTrader..."

            self.bridge.apply_snapshot(
                symbols=self.client.get_watchlist(),
                tick=self.client.get_tick(sym),
                candles=candles,
                positions=self.client.get_positions(),
                account=self.client.get_account_summary(),
                mode=c_mode,
                data_source="ctrader",
                status_message=status_msg,
            )
            return

        candles = self.tv_client.get_candles(sym, tf, chart_mode=mode)
        tv_mode = self.tv_client.mode
        if not candles and tv_mode == "CONNECTION_ERROR":
            status_msg = (
                self.tv_client.last_error
                or f"Failed to fetch live TradingView data for {sym}."
            )
        elif not candles and tv_mode in ("TRADINGVIEW", "YAHOO_FALLBACK"):
            tv_mode = "CONNECTION_ERROR"
            status_msg = f"No live candle bars returned for {sym} ({tf})."
        elif candles:
            status_msg = self.tv_client.provider_detail
        else:
            tv_mode = "CONNECTING"
            status_msg = f"Fetching live TradingView bars for {sym} ({tf})..."

        self.bridge.apply_snapshot(
            symbols=self.tv_client.get_watchlist(),
            tick=self.tv_client.get_tick(sym),
            candles=candles,
            positions=[],
            account={},
            mode=tv_mode,
            data_source="tradingview",
            status_message=status_msg,
        )

    async def _push_ipc_state(self) -> None:
        await self.daemon.ipc_bus.push_state_update(
            self.WIDGET_ID,
            {
                "symbol": self.bridge.activeSymbol,
                "timeframe": self.bridge.activeTimeframe,
                "chart_mode": self.bridge.chartMode,
                "bid": self.bridge.bidPrice,
                "ask": self.bridge.askPrice,
                "unrealized_pnl": self.bridge.totalUnrealizedPnl,
                "is_expanded": self._is_expanded,
                "mitosis_open": self._mitosis_open,
                "data_source": self._active_provider,
                "connection_mode": self.bridge.connectionMode,
            },
        )

    async def _handle_config_updated(self, _topic: str, payload: dict[str, Any]) -> None:
        cfg = payload.get("config") if isinstance(payload, dict) else None
        if not isinstance(cfg, dict):
            cfg = getattr(self.daemon, "config", {})
        await self.apply_config(cfg)

    async def _handle_layout_cmd(self, _topic: str, payload: dict[str, Any]) -> None:
        if payload.get("widget_id") != self.WIDGET_ID:
            return
        mode = str(payload.get("mode", ""))
        if mode in ("mini_tucked", "compact"):
            self.bridge.set_compact_state(True)
            await self.set_graph_expanded(False)
        elif mode == "expanded":
            self.bridge.set_compact_state(False)

    async def set_expanded(self, expanded: bool) -> bool:
        """Toggle 2xW x 3xH (960x930) expansion and publish spatial_expand/collapse."""
        target = bool(expanded)
        prev = self._is_expanded
        self._is_expanded = target
        self.bridge.update_layout_flags(self._is_expanded, self._mitosis_open)

        if target and not prev:
            await self.daemon.ipc_bus.publish(
                "spatial_expand", {"trigger": SPATIAL_TRIGGER_EXPANDED}
            )
        elif not target and prev:
            await self.daemon.ipc_bus.publish(
                "spatial_collapse", {"trigger": SPATIAL_TRIGGER_EXPANDED}
            )
        return self._is_expanded

    async def set_mitosis_open(self, open_state: bool) -> bool:
        """Toggle Left Mitosis W2 (380x420) and publish spatial_expand/collapse."""
        target = bool(open_state)
        prev = self._mitosis_open
        self._mitosis_open = target
        self.bridge.update_layout_flags(self._is_expanded, self._mitosis_open)

        if target and not prev:
            await self.daemon.ipc_bus.publish(
                "spatial_expand", {"trigger": SPATIAL_TRIGGER_W2}
            )
        elif not target and prev:
            await self.daemon.ipc_bus.publish(
                "spatial_collapse", {"trigger": SPATIAL_TRIGGER_W2}
            )
        return self._mitosis_open

    async def set_graph_expanded(self, expanded: bool) -> bool:
        """Simultaneously toggle 2xW x 3xH expand and Left Mitosis W2."""
        target = bool(expanded)
        await self.set_expanded(target)
        await self.set_mitosis_open(target)
        await self._push_ipc_state()
        return target

    def launch_tradingview(
        self, symbol: str | None = None, timeframe: str | None = None
    ) -> LaunchResult:
        sym = symbol or self.bridge.activeSymbol
        tf = timeframe or self.bridge.activeTimeframe
        return launch_tradingview(
            symbol=sym,
            timeframe=tf,
            run_cmd=self._tv_run_cmd,
            spawn_cmd=self._tv_spawn_cmd,
            which_fn=self._tv_which_fn,
        )

    async def handle_action(self, action: str, args: dict[str, Any]) -> Any:
        if action == "select_symbol":
            self.bridge.set_active_symbol_state(str(args.get("symbol", "XAUUSD")))
            await self.refresh_now()
            await self._push_ipc_state()
            return {"ok": True, "symbol": self.bridge.activeSymbol}
        if action == "select_timeframe":
            tf = str(args.get("timeframe", "1h")).strip().lower()
            if tf in self.bridge.availableTimeframes:
                self.bridge._active_timeframe = tf
                await self.refresh_now()
                await self._push_ipc_state()
            return {"ok": True, "timeframe": self.bridge.activeTimeframe}
        if action == "set_chart_mode":
            self.bridge.setChartMode(str(args.get("mode", "Candles")))
            return {"ok": True, "chart_mode": self.bridge.chartMode}
        if action == "expand":
            state = await self.set_expanded(True)
            return {"ok": True, "expanded": state}
        if action == "collapse":
            state = await self.set_expanded(False)
            return {"ok": True, "expanded": state}
        if action == "open_w2":
            state = await self.set_mitosis_open(True)
            return {"ok": True, "mitosis_open": state}
        if action == "close_w2":
            state = await self.set_mitosis_open(False)
            return {"ok": True, "mitosis_open": state}
        if action == "toggle_expand":
            state = await self.set_graph_expanded(not (self._is_expanded and self._mitosis_open))
            return {"ok": True, "expanded": state, "mitosis_open": state}
        if action == "launch_tradingview":
            res = self.launch_tradingview(
                symbol=args.get("symbol"), timeframe=args.get("timeframe")
            )
            return {"ok": res.launched, "tier": res.tier, "target": res.target}
        if action == "refresh":
            ok = await self.refresh_now()
            await self._push_ipc_state()
            return {"ok": ok, "connection_mode": self.bridge.connectionMode}
        return await super().handle_action(action, args)
