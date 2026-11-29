"""Native Paper & Live Trade Journal store + analytics (paper-forex-journal-v1 compatible)."""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.paths import AppPaths

logger = logging.getLogger(__name__)

SETUP_OPTIONS: tuple[str, ...] = (
    "Support / resistance bounce",
    "Breakout",
    "Trend pullback",
    "Range reversal",
    "News / central bank",
    "Gut feeling",
    "Other",
)

MOOD_OPTIONS: tuple[str, ...] = (
    "Calm",
    "Excited",
    "Bored",
    "Anxious",
    "Revenge (after a loss)",
    "FOMO",
)


def pip_size_for_pair(pair: str) -> float:
    p = str(pair or "").upper()
    if "JPY" in p:
        return 0.01
    if any(k in p for k in ("XAU", "GOLD", "BTC", "ETH", "US100", "NAS", "SPX", "DAX", "US30")):
        return 0.1
    return 0.0001


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return f
    except (TypeError, ValueError):
        return None


def compute_r_multiple(
    entry: float,
    stop: float,
    exit_price: float | None,
) -> float | None:
    if exit_price is None:
        return None
    denom = entry - stop
    if abs(denom) <= 1e-12:
        return None
    return (exit_price - entry) / denom


def _normalize_trade(raw: dict[str, Any]) -> dict[str, Any] | None:
    entry = _safe_float(raw.get("entry"))
    stop = _safe_float(raw.get("stop"))
    if entry is None or stop is None or abs(entry - stop) <= 1e-12:
        return None
    raw_dir = raw.get("dir", 1)
    try:
        direction = 1 if int(raw_dir) >= 0 else -1
    except (TypeError, ValueError):
        direction = 1 if str(raw_dir).strip().lower() in ("1", "long", "buy") else -1

    # Ensure stop sits on valid side of entry; infer direction if imported dirty
    if (entry - stop) * direction <= 0:
        direction = 1 if entry > stop else -1

    tid = raw.get("id")
    try:
        tid_int = int(tid)
    except (TypeError, ValueError):
        tid_int = int(time.time() * 1000)

    target = _safe_float(raw.get("target"))
    exit_p = _safe_float(raw.get("exit"))
    try:
        conf = max(1, min(5, int(raw.get("conf", 3))))
    except (TypeError, ValueError):
        conf = 3

    pair = str(raw.get("pair", "EUR/USD")).strip().upper() or "EUR/USD"
    setup = str(raw.get("setup", "Other")).strip() or "Other"
    mood = str(raw.get("mood", "Calm")).strip() or "Calm"
    why = str(raw.get("why", "")).strip()
    lesson = str(raw.get("lesson", "")).strip()
    plan = bool(raw.get("plan", True))

    return {
        "id": tid_int,
        "pair": pair,
        "dir": direction,
        "entry": entry,
        "stop": stop,
        "target": target,
        "exit": exit_p,
        "setup": setup,
        "conf": conf,
        "mood": mood,
        "why": why,
        "lesson": lesson,
        "plan": plan,
    }


def _symbol_key(pair: str) -> str:
    return str(pair or "").upper().replace("/", "").replace(":", "").strip()


class TradeJournalStore:
    """Atomic JSON-persisted trade journal with R-multiple analytics and HTML-JSON compat."""

    def __init__(self, path: Path | None = None) -> None:
        self.path: Path = path or (AppPaths.user_data_dir() / "trade_journal.json")
        self.state: dict[str, Any] = {
            "start": 10000.0,
            "risk": 1.0,
            "currency": "EUR",
            "trades": [],
        }
        self.load()

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            return self.state
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._apply_raw_dict(raw, merge=False)
        except Exception:
            logger.warning("Failed loading trade journal from %s", self.path, exc_info=True)
        return self.state

    def _apply_raw_dict(self, raw: dict[str, Any], *, merge: bool) -> int:
        start = _safe_float(raw.get("start"))
        if start is not None and start >= 1.0:
            self.state["start"] = round(start, 2)
        risk = _safe_float(raw.get("risk"))
        if risk is not None and 0.05 <= risk <= 25.0:
            self.state["risk"] = round(risk, 2)
        ccy = str(raw.get("currency", self.state.get("currency", "EUR"))).strip().upper()
        if ccy in ("EUR", "USD", "GBP", "CHF", "JPY"):
            self.state["currency"] = ccy

        raw_trades = raw.get("trades")
        if not isinstance(raw_trades, list):
            return 0

        existing_by_id: dict[int, dict[str, Any]] = (
            {int(t["id"]): t for t in self.state["trades"]} if merge else {}
        )
        added = 0
        for item in raw_trades:
            if not isinstance(item, dict):
                continue
            norm = _normalize_trade(item)
            if norm is None:
                continue
            if norm["id"] not in existing_by_id:
                added += 1
            existing_by_id[norm["id"]] = norm

        merged_list = sorted(existing_by_id.values(), key=lambda t: int(t["id"]))
        self.state["trades"] = merged_list
        return added

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.state, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def update_settings(
        self,
        *,
        start: float | None = None,
        risk: float | None = None,
        currency: str | None = None,
    ) -> dict[str, Any]:
        if start is not None and float(start) >= 1.0:
            self.state["start"] = round(float(start), 2)
        if risk is not None and 0.05 <= float(risk) <= 25.0:
            self.state["risk"] = round(float(risk), 2)
        if currency is not None:
            ccy = str(currency).strip().upper()
            if ccy in ("EUR", "USD", "GBP", "CHF", "JPY"):
                self.state["currency"] = ccy
        self.save()
        return self.get_settings()

    def get_settings(self) -> dict[str, Any]:
        start = float(self.state.get("start", 10000.0))
        risk = float(self.state.get("risk", 1.0))
        return {
            "start": start,
            "risk": risk,
            "currency": str(self.state.get("currency", "EUR")),
            "one_r_amount": round(start * risk / 100.0, 2),
        }

    def add_trade(self, payload: dict[str, Any]) -> tuple[bool, str, dict[str, Any] | None]:
        entry = _safe_float(payload.get("entry"))
        stop = _safe_float(payload.get("stop"))
        if entry is None or stop is None:
            return (False, "Entry and Stop-Loss prices are required.", None)
        try:
            direction = 1 if int(payload.get("dir", 1)) >= 0 else -1
        except (TypeError, ValueError):
            direction = 1 if str(payload.get("dir", "1")).strip().lower() in ("1", "long", "buy") else -1

        if (entry - stop) * direction <= 0:
            side_msg = "below" if direction > 0 else "above"
            dir_word = "Long" if direction > 0 else "Short"
            return (False, f"For a {dir_word}, stop-loss must be {side_msg} entry.", None)

        target = _safe_float(payload.get("target"))
        if target is not None and (target - entry) * direction <= 0:
            return (False, "Target is on the wrong side of entry.", None)

        norm = _normalize_trade(
            {
                **payload,
                "id": payload.get("id") or int(time.time() * 1000),
                "dir": direction,
                "entry": entry,
                "stop": stop,
                "target": target,
            }
        )
        if norm is None:
            return (False, "Invalid trade parameters.", None)

        # Ensure unique epoch-ms id if multiple added in same ms
        existing_ids = {int(t["id"]) for t in self.state["trades"]}
        while norm["id"] in existing_ids:
            norm["id"] += 1

        self.state["trades"].append(norm)
        self.save()
        return (True, f"Logged {norm['pair']} {'Long' if direction > 0 else 'Short'}", norm)

    def close_trade(
        self, trade_id: int, exit_price: float, lesson: str = ""
    ) -> tuple[bool, str]:
        ep = _safe_float(exit_price)
        if ep is None:
            return (False, "Valid exit price required.")
        for t in self.state["trades"]:
            if int(t["id"]) == int(trade_id):
                t["exit"] = ep
                if lesson.strip():
                    t["lesson"] = lesson.strip()
                self.save()
                r_val = compute_r_multiple(t["entry"], t["stop"], ep)
                r_str = f"{r_val:+.2f}R" if r_val is not None else ""
                return (True, f"Closed {t['pair']} at {ep} ({r_str})")
        return (False, "Trade not found.")

    def delete_trade(self, trade_id: int) -> bool:
        before = len(self.state["trades"])
        self.state["trades"] = [
            t for t in self.state["trades"] if int(t["id"]) != int(trade_id)
        ]
        if len(self.state["trades"]) != before:
            self.save()
            return True
        return False

    def compute_stats(
        self, live_quotes: dict[str, dict[str, float]] | None = None
    ) -> dict[str, Any]:
        """Compute full Paper Forex Journal stats, equity curve, setup & mood breakdowns."""
        start = float(self.state.get("start", 10000.0))
        risk_pct = float(self.state.get("risk", 1.0))
        ccy = str(self.state.get("currency", "EUR"))
        risk_amt = start * risk_pct / 100.0

        quotes_norm: dict[str, dict[str, float]] = {}
        if live_quotes:
            for k, v in live_quotes.items():
                quotes_norm[_symbol_key(k)] = v

        trades = list(self.state.get("trades", []))
        closed_rs: list[float] = []
        ruled_rs: list[float] = []
        broke_rs: list[float] = []
        setup_map: dict[str, list[float]] = {}
        mood_map: dict[str, list[float]] = {}

        equity = start
        peak = start
        max_dd = 0.0
        cum_r = 0.0
        equity_curve: list[dict[str, Any]] = [
            {"index": 0, "r_cum": 0.0, "balance": round(start, 2), "label": "Start"}
        ]

        open_count = 0
        unrealized_r_total = 0.0

        for idx, t in enumerate(trades, start=1):
            r_val = compute_r_multiple(t["entry"], t["stop"], t.get("exit"))
            if r_val is None:
                open_count += 1
                q = quotes_norm.get(_symbol_key(t["pair"]))
                if q:
                    mark = float(q.get("bid", 0.0) if t["dir"] > 0 else q.get("ask", 0.0))
                    if mark <= 0:
                        mark = float(q.get("bid", 0.0) or q.get("ask", 0.0))
                    if mark > 0:
                        ur = compute_r_multiple(t["entry"], t["stop"], mark)
                        if ur is not None:
                            unrealized_r_total += ur
                continue

            closed_rs.append(r_val)
            cum_r += r_val
            equity += r_val * risk_amt
            peak = max(peak, equity)
            if peak > 0:
                max_dd = max(max_dd, (peak - equity) / peak * 100.0)
            equity_curve.append(
                {
                    "index": len(closed_rs),
                    "r_cum": round(cum_r, 2),
                    "balance": round(equity, 2),
                    "label": str(t["pair"]),
                }
            )

            if t.get("plan", True):
                ruled_rs.append(r_val)
            else:
                broke_rs.append(r_val)

            setup_map.setdefault(str(t.get("setup", "Other")), []).append(r_val)
            mood_map.setdefault(str(t.get("mood", "Calm")), []).append(r_val)

        n = len(closed_rs)
        wins = [r for r in closed_rs if r > 0]
        losses = [r for r in closed_rs if r <= 0]
        win_rate = (len(wins) / float(n) * 100.0) if n > 0 else 0.0
        avg_win = (sum(wins) / float(len(wins))) if wins else 0.0
        avg_loss = (sum(losses) / float(len(losses))) if losses else 0.0
        expectancy = (sum(closed_rs) / float(n)) if n > 0 else 0.0
        gross_win = sum(wins)
        gross_loss = abs(sum(losses))
        profit_factor = (gross_win / gross_loss) if gross_loss > 1e-9 else (gross_win if gross_win > 0 else 0.0)
        realized_pnl = sum(closed_rs) * risk_amt
        realized_pnl_pct = (realized_pnl / start * 100.0) if start > 0 else 0.0
        unrealized_pnl = unrealized_r_total * risk_amt

        def _build_breakdown(bucket: dict[str, list[float]]) -> list[dict[str, Any]]:
            rows = []
            for name, rs in bucket.items():
                cnt = len(rs)
                wr = sum(1 for r in rs if r > 0) / float(cnt) * 100.0 if cnt else 0.0
                avg_r = sum(rs) / float(cnt) if cnt else 0.0
                rows.append(
                    {
                        "name": name,
                        "count": cnt,
                        "win_rate": round(wr, 0),
                        "avg_r": round(avg_r, 2),
                    }
                )
            rows.sort(key=lambda x: (-x["count"], -x["avg_r"]))
            return rows

        return {
            "starting_balance": round(start, 2),
            "balance": round(start + realized_pnl, 2),
            "currency": ccy,
            "risk_pct": round(risk_pct, 2),
            "one_r_amount": round(risk_amt, 2),
            "realized_pnl": round(realized_pnl, 2),
            "realized_pnl_pct": round(realized_pnl_pct, 1),
            "unrealized_r": round(unrealized_r_total, 2),
            "unrealized_pnl": round(unrealized_pnl, 2),
            "closed_count": n,
            "open_count": open_count,
            "total_count": len(trades),
            "win_rate_pct": round(win_rate, 0),
            "avg_win_r": round(avg_win, 2),
            "avg_loss_r": round(avg_loss, 2),
            "expectancy_r": round(expectancy, 2),
            "profit_factor": round(profit_factor, 2),
            "max_drawdown_pct": round(max_dd, 1),
            "rules_followed_count": len(ruled_rs),
            "rules_followed_avg_r": round(sum(ruled_rs) / float(len(ruled_rs)), 2) if ruled_rs else 0.0,
            "rules_broken_count": len(broke_rs),
            "rules_broken_avg_r": round(sum(broke_rs) / float(len(broke_rs)), 2) if broke_rs else 0.0,
            "equity_curve": equity_curve,
            "setup_breakdown": _build_breakdown(setup_map),
            "mood_breakdown": _build_breakdown(mood_map),
        }

    def get_decorated_trades(
        self, live_quotes: dict[str, dict[str, float]] | None = None
    ) -> list[dict[str, Any]]:
        """Return newest-first trade list decorated with R-multiple, P&L, pips & live unrealized R."""
        start = float(self.state.get("start", 10000.0))
        risk_pct = float(self.state.get("risk", 1.0))
        ccy = str(self.state.get("currency", "EUR"))
        risk_amt = start * risk_pct / 100.0

        quotes_norm: dict[str, dict[str, float]] = {}
        if live_quotes:
            for k, v in live_quotes.items():
                quotes_norm[_symbol_key(k)] = v

        out: list[dict[str, Any]] = []
        for t in reversed(self.state.get("trades", [])):
            is_open = t.get("exit") is None
            r_val = compute_r_multiple(t["entry"], t["stop"], t.get("exit"))
            live_price = 0.0
            live_r: float | None = None
            if is_open:
                q = quotes_norm.get(_symbol_key(t["pair"]))
                if q:
                    live_price = float(q.get("bid", 0.0) if t["dir"] > 0 else q.get("ask", 0.0))
                    if live_price <= 0:
                        live_price = float(q.get("bid", 0.0) or q.get("ask", 0.0))
                    if live_price > 0:
                        live_r = compute_r_multiple(t["entry"], t["stop"], live_price)

            eff_r = r_val if not is_open else live_r
            pnl = (eff_r * risk_amt) if eff_r is not None else 0.0
            pips = 0.0
            ref_exit = t.get("exit") if not is_open else (live_price if live_price > 0 else None)
            if ref_exit is not None:
                pips = t["dir"] * (ref_exit - t["entry"]) / pip_size_for_pair(t["pair"])

            dt = datetime.fromtimestamp(int(t["id"]) / 1000.0, tz=timezone.utc).astimezone()
            date_str = dt.strftime("%Y-%m-%d %H:%M")

            out.append(
                {
                    **t,
                    "is_open": is_open,
                    "dir_label": "LONG" if t["dir"] > 0 else "SHORT",
                    "r_multiple": round(eff_r, 2) if eff_r is not None else 0.0,
                    "has_r": eff_r is not None,
                    "r_text": f"{eff_r:+.2f}R" if eff_r is not None else "OPEN",
                    "pnl": round(pnl, 2),
                    "pnl_text": f"{pnl:+.0f} {ccy}" if eff_r is not None else "--",
                    "pips_text": f"{pips:+.0f} pips" if ref_exit is not None else "--",
                    "live_price": live_price,
                    "date_text": date_str,
                }
            )
        return out

    def export_json_string(self) -> str:
        """Export in paper-forex-journal-v1 compatible JSON format."""
        return json.dumps(
            {
                "format": "paper-forex-journal-v1",
                "start": self.state["start"],
                "risk": self.state["risk"],
                "currency": self.state.get("currency", "EUR"),
                "trades": self.state["trades"],
            },
            indent=2,
        )

    def export_json_file(self, target_dir: Path | None = None) -> Path:
        out_dir = target_dir or (AppPaths.user_data_dir() / "exports")
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out_path = out_dir / f"trade_journal_{stamp}.json"
        out_path.write_text(self.export_json_string() + "\n", encoding="utf-8")
        return out_path

    def export_csv_file(self, target_dir: Path | None = None) -> Path:
        out_dir = target_dir or (AppPaths.user_data_dir() / "exports")
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out_path = out_dir / f"trade_journal_{stamp}.csv"

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "id",
                "date",
                "pair",
                "direction",
                "entry",
                "stop",
                "target",
                "exit",
                "r_multiple",
                "setup",
                "confidence",
                "mood",
                "followed_rules",
                "why",
                "lesson",
            ]
        )
        for t in self.state.get("trades", []):
            r_val = compute_r_multiple(t["entry"], t["stop"], t.get("exit"))
            dt = datetime.fromtimestamp(int(t["id"]) / 1000.0, tz=timezone.utc).isoformat()
            writer.writerow(
                [
                    t["id"],
                    dt,
                    t["pair"],
                    "Long" if t["dir"] > 0 else "Short",
                    t["entry"],
                    t["stop"],
                    t.get("target") if t.get("target") is not None else "",
                    t.get("exit") if t.get("exit") is not None else "",
                    f"{r_val:.2f}" if r_val is not None else "",
                    t.get("setup", ""),
                    t.get("conf", 3),
                    t.get("mood", ""),
                    "yes" if t.get("plan", True) else "no",
                    t.get("why", ""),
                    t.get("lesson", ""),
                ]
            )
        out_path.write_text(buf.getvalue(), encoding="utf-8")
        return out_path

    def import_json(self, raw_text_or_path: str) -> tuple[bool, str, int]:
        """Import JSON string or JSON file path (supports paper-forex-journal-v1)."""
        text = str(raw_text_or_path or "").strip()
        if not text:
            return (False, "No JSON data or file path provided.", 0)
        try:
            if not text.startswith("{"):
                p = Path(text).expanduser()
                if not p.is_file():
                    return (False, f"File not found: {p}", 0)
                text = p.read_text(encoding="utf-8")
            parsed = json.loads(text)
            if not isinstance(parsed, dict):
                return (False, "Invalid journal JSON object.", 0)
            added = self._apply_raw_dict(parsed, merge=True)
            self.save()
            return (True, f"Imported {added} trade(s) from journal JSON", added)
        except Exception as exc:
            return (False, f"Import failed: {exc}", 0)

