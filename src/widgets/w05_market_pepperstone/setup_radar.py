"""Confluence Setup Radar: S/R zone clustering, EMA/RSI/ATR/Squeeze & actionable setups.

Pure-Python OHLCV analyzer designed to highlight *when* and *why* a move is setting up
without repainting or generating noisy raw crossover spam.
"""
from __future__ import annotations

import math
from typing import Any


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _format_price(symbol: str, price: float) -> str:
    if price <= 0:
        return "--"
    sym = symbol.upper()
    if "JPY" in sym:
        return f"{price:.3f}"
    if price >= 1000:
        return f"{price:.2f}"
    if price >= 20:
        return f"{price:.3f}"
    return f"{price:.5f}"


def compute_ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    p = max(1, int(period))
    k = 2.0 / (p + 1.0)
    out: list[float] = []
    ema = values[0]
    for i, v in enumerate(values):
        ema = v if i == 0 else (v * k + ema * (1.0 - k))
        out.append(ema)
    return out


def compute_atr(candles: list[dict[str, Any]], period: int = 14) -> list[float]:
    if not candles:
        return []
    trs: list[float] = []
    prev_close = _safe_float(candles[0].get("close"))
    for i, c in enumerate(candles):
        hi = _safe_float(c.get("high"))
        lo = _safe_float(c.get("low"))
        cl = _safe_float(c.get("close"))
        if i == 0:
            tr = max(0.0, hi - lo)
        else:
            tr = max(hi - lo, abs(hi - prev_close), abs(lo - prev_close))
        trs.append(tr)
        prev_close = cl

    p = max(1, int(period))
    out: list[float] = []
    atr = trs[0]
    for i, tr in enumerate(trs):
        if i == 0:
            atr = tr
        elif i < p:
            atr = sum(trs[: i + 1]) / float(i + 1)
        else:
            atr = ((atr * (p - 1)) + tr) / float(p)
        out.append(atr)
    return out


def compute_rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < 3:
        return 50.0
    p = min(period, len(closes) - 1)
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(0.0, diff))
        losses.append(max(0.0, -diff))

    avg_gain = sum(gains[:p]) / float(p)
    avg_loss = sum(losses[:p]) / float(p)
    for i in range(p, len(gains)):
        avg_gain = (avg_gain * (p - 1) + gains[i]) / float(p)
        avg_loss = (avg_loss * (p - 1) + losses[i]) / float(p)

    if avg_loss <= 1e-12:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def compute_volatility_squeeze(
    candles: list[dict[str, Any]],
    atr_series: list[float],
    period: int = 20,
    bb_mult: float = 2.0,
    kc_mult: float = 1.5,
) -> tuple[bool, int, bool]:
    """Return ``(squeeze_active, squeeze_bars, squeeze_just_fired)``."""
    n = len(candles)
    if n < period + 2:
        return (False, 0, False)
    closes = [_safe_float(c.get("close")) for c in candles]
    ema20 = compute_ema(closes, period)

    flags: list[bool] = []
    for idx in range(period - 1, n):
        window = closes[idx - period + 1 : idx + 1]
        mean = sum(window) / float(period)
        var = sum((x - mean) ** 2 for x in window) / float(period)
        std = math.sqrt(max(0.0, var))
        bb_upper = mean + bb_mult * std
        bb_lower = mean - bb_mult * std
        atr = atr_series[idx] if idx < len(atr_series) else 0.0
        kc_upper = ema20[idx] + kc_mult * atr
        kc_lower = ema20[idx] - kc_mult * atr
        flags.append(bb_upper < kc_upper and bb_lower > kc_lower and atr > 0)

    if not flags:
        return (False, 0, False)

    active = bool(flags[-1])
    streak = 0
    for f in reversed(flags):
        if f:
            streak += 1
        else:
            break

    just_fired = False
    if not active and len(flags) >= 4:
        prev_streak = 0
        for f in reversed(flags[:-1]):
            if f:
                prev_streak += 1
            else:
                break
        if prev_streak >= 3:
            just_fired = True

    return (active, streak, just_fired)


def cluster_sr_zones(
    candles: list[dict[str, Any]],
    atr: float,
    *,
    max_zones_each_side: int = 2,
) -> list[dict[str, Any]]:
    """Find fractal swing pivots and merge nearby levels within 0.35 * ATR into S/R zones."""
    n = len(candles)
    if n < 7 or atr <= 0:
        return []

    highs = [_safe_float(c.get("high")) for c in candles]
    lows = [_safe_float(c.get("low")) for c in candles]
    closes = [_safe_float(c.get("close")) for c in candles]
    opens = [_safe_float(c.get("open")) for c in candles]
    last_close = closes[-1]

    pivots: list[dict[str, Any]] = []
    for i in range(2, n - 2):
        # Fractal swing high
        if (
            highs[i] >= highs[i - 1]
            and highs[i] >= highs[i - 2]
            and highs[i] >= highs[i + 1]
            and highs[i] >= highs[i + 2]
        ):
            upper_wick = highs[i] - max(opens[i], closes[i])
            bar_rng = max(1e-9, highs[i] - lows[i])
            pivots.append(
                {
                    "price": highs[i],
                    "idx": i,
                    "rejection": min(1.0, upper_wick / bar_rng),
                }
            )
        # Fractal swing low
        if (
            lows[i] <= lows[i - 1]
            and lows[i] <= lows[i - 2]
            and lows[i] <= lows[i + 1]
            and lows[i] <= lows[i + 2]
        ):
            lower_wick = min(opens[i], closes[i]) - lows[i]
            bar_rng = max(1e-9, highs[i] - lows[i])
            pivots.append(
                {
                    "price": lows[i],
                    "idx": i,
                    "rejection": min(1.0, lower_wick / bar_rng),
                }
            )

    if not pivots:
        return []

    merge_dist = max(atr * 0.35, abs(last_close) * 0.0004)
    pivots.sort(key=lambda p: p["price"])

    clusters: list[list[dict[str, Any]]] = []
    for pv in pivots:
        if not clusters:
            clusters.append([pv])
            continue
        cur = clusters[-1]
        cur_mid = sum(x["price"] for x in cur) / float(len(cur))
        if abs(pv["price"] - cur_mid) <= merge_dist:
            cur.append(pv)
        else:
            clusters.append([pv])

    zones: list[dict[str, Any]] = []
    for cl in clusters:
        prices = [x["price"] for x in cl]
        z_low = min(prices)
        z_high = max(prices)
        z_mid = sum(prices) / float(len(prices))
        pad = max(atr * 0.10, (z_high - z_low) * 0.15)
        band_low = z_low - pad
        band_high = z_high + pad

        # Count additional bar touches across the lookback (excluding the very last bar)
        touch_bars = 0
        for i in range(max(0, n - 80), n - 1):
            if highs[i] >= band_low and lows[i] <= band_high:
                touch_bars += 1
        touches = max(len(cl), min(touch_bars, len(cl) + 4))
        recency = max(x["idx"] for x in cl) / float(max(1, n - 1))
        avg_rej = sum(x["rejection"] for x in cl) / float(len(cl))
        strength = round(touches * 1.6 + recency * 1.4 + avg_rej * 1.0, 2)
        kind = "resistance" if z_mid >= last_close else "support"
        dist_atr = abs(z_mid - last_close) / max(atr, 1e-9)
        zones.append(
            {
                "kind": kind,
                "low": round(band_low, 6),
                "high": round(band_high, 6),
                "mid": round(z_mid, 6),
                "touches": int(touches),
                "strength": strength,
                "dist_atr": round(dist_atr, 2),
            }
        )

    # Pick strongest & closest zones on each side (avoid far-away noise)
    res_zones = [z for z in zones if z["kind"] == "resistance"]
    sup_zones = [z for z in zones if z["kind"] == "support"]

    res_zones.sort(key=lambda z: (z["dist_atr"] > 5.0, -z["strength"], z["dist_atr"]))
    sup_zones.sort(key=lambda z: (z["dist_atr"] > 5.0, -z["strength"], z["dist_atr"]))

    selected = res_zones[:max_zones_each_side] + sup_zones[:max_zones_each_side]
    selected.sort(key=lambda z: z["mid"], reverse=True)
    return selected


def analyze_candles(
    symbol: str,
    timeframe: str,
    candles: list[dict[str, Any]],
) -> dict[str, Any]:
    """Analyze OHLCV candles into S/R zones, confluence score (0-5), checklist & levels."""
    sym = str(symbol or "XAUUSD").strip().upper()
    tf = str(timeframe or "1h").strip().lower()
    if not candles or len(candles) < 12:
        return {
            "symbol": sym,
            "timeframe": tf,
            "has_data": False,
            "bias": "NEUTRAL",
            "direction": 0,
            "setup_type": "WAITING",
            "setup_label": "Insufficient Bars",
            "badge": "",
            "badge_tone": "neutral",
            "score": 0,
            "max_score": 5,
            "checklist": [],
            "sr_zones": [],
            "entry": 0.0,
            "stop_loss": 0.0,
            "target_2r": 0.0,
            "target_3r": 0.0,
            "entry_text": "--",
            "stop_text": "--",
            "target_2r_text": "--",
            "target_3r_text": "--",
            "rr_ratio": 0.0,
            "atr": 0.0,
            "rsi": 50.0,
            "ema20": 0.0,
            "ema50": 0.0,
            "ema200": 0.0,
            "squeeze_active": False,
            "squeeze_bars": 0,
            "summary": "Waiting for enough candle history to run Confluence Radar.",
            "journal_setup_hint": "Other",
        }

    closes = [_safe_float(c.get("close")) for c in candles]
    opens = [_safe_float(c.get("open")) for c in candles]
    highs = [_safe_float(c.get("high")) for c in candles]
    lows = [_safe_float(c.get("low")) for c in candles]

    ema20_s = compute_ema(closes, 20)
    ema50_s = compute_ema(closes, 50)
    ema200_s = compute_ema(closes, min(200, len(closes)))
    atr_s = compute_atr(candles, 14)

    last_close = closes[-1]
    prev_close = closes[-2]
    last_open = opens[-1]
    last_high = highs[-1]
    last_low = lows[-1]
    atr = max(atr_s[-1], abs(last_close) * 0.0003)
    rsi = round(compute_rsi(closes, 14), 1)
    ema20 = ema20_s[-1]
    ema50 = ema50_s[-1]
    ema200 = ema200_s[-1]

    squeeze_active, squeeze_bars, squeeze_fired = compute_volatility_squeeze(candles, atr_s)

    # Cluster S/R using history up to the bar before the last close so breakouts stand out
    history_for_sr = candles[:-1] if len(candles) >= 16 else candles
    sr_zones = cluster_sr_zones(history_for_sr, atr, max_zones_each_side=2)

    bar_range = max(1e-9, last_high - last_low)
    body = abs(last_close - last_open)
    body_ratio = body / bar_range
    is_bull_bar = last_close > last_open
    is_bear_bar = last_close < last_open
    lower_wick_ratio = (min(last_open, last_close) - last_low) / bar_range
    upper_wick_ratio = (last_high - max(last_open, last_close)) / bar_range

    trend_bull = ema20 > ema50 and last_close >= ema50
    trend_bear = ema20 < ema50 and last_close <= ema50

    nearest_res = min(
        (z for z in sr_zones if z["mid"] >= prev_close * 0.9999),
        key=lambda z: abs(z["mid"] - prev_close),
        default=None,
    )
    nearest_sup = min(
        (z for z in sr_zones if z["mid"] <= prev_close * 1.0001),
        key=lambda z: abs(z["mid"] - prev_close),
        default=None,
    )

    # Fallback structure levels if sparse pivots
    if nearest_res is None:
        hi_ref = max(highs[-22:-1]) if len(highs) > 22 else max(highs[:-1])
        nearest_res = {
            "kind": "resistance",
            "low": hi_ref - atr * 0.12,
            "high": hi_ref + atr * 0.12,
            "mid": hi_ref,
            "touches": 2,
            "strength": 2.5,
            "dist_atr": round(abs(hi_ref - last_close) / atr, 2),
        }
    if nearest_sup is None:
        lo_ref = min(lows[-22:-1]) if len(lows) > 22 else min(lows[:-1])
        nearest_sup = {
            "kind": "support",
            "low": lo_ref - atr * 0.12,
            "high": lo_ref + atr * 0.12,
            "mid": lo_ref,
            "touches": 2,
            "strength": 2.5,
            "dist_atr": round(abs(lo_ref - last_close) / atr, 2),
        }

    # Evaluate the 4 Setup Candidates
    setup_type = "RANGE"
    setup_label = "No Clear Setup (Consolidating)"
    badge = ""
    badge_tone = "neutral"
    direction = 0
    journal_setup_hint = "Other"
    anchor_zone = nearest_sup if trend_bull else nearest_res
    checklist: list[dict[str, Any]] = []

    # 1. Bullish Breakout above resistance
    bull_breakout = (
        nearest_res is not None
        and last_close > nearest_res["high"]
        and prev_close <= nearest_res["high"] + atr * 0.20
    )
    # 2. Bearish Breakdown below support
    bear_breakdown = (
        nearest_sup is not None
        and last_close < nearest_sup["low"]
        and prev_close >= nearest_sup["low"] - atr * 0.20
    )

    # 3. Breakout Retest (broke level 2..8 bars ago and now retesting that zone)
    bull_retest = False
    bear_retest = False
    if not bull_breakout and not bear_breakdown and len(candles) >= 12:
        for z in sr_zones:
            # Bullish retest: zone sits just below close, price dipped into zone and closed above
            if (
                last_close >= z["low"]
                and last_low <= z["high"] + atr * 0.25
                and abs(last_close - z["mid"]) <= atr * 0.85
                and min(closes[-10:-2]) < z["low"]
                and max(closes[-6:-1]) > z["high"]
            ):
                bull_retest = True
                anchor_zone = z
                break
            # Bearish retest: zone sits just above close, price rallied into zone and closed below
            if (
                last_close <= z["high"]
                and last_high >= z["low"] - atr * 0.25
                and abs(last_close - z["mid"]) <= atr * 0.85
                and max(closes[-10:-2]) > z["high"]
                and min(closes[-6:-1]) < z["low"]
            ):
                bear_retest = True
                anchor_zone = z
                break

    # 4. S/R Bounce (price testing strong S/R zone with rejection)
    at_support = (
        nearest_sup is not None
        and (last_low <= nearest_sup["high"] + atr * 0.30)
        and last_close >= nearest_sup["low"] - atr * 0.15
        and (is_bull_bar or lower_wick_ratio >= 0.35)
    )
    at_resistance = (
        nearest_res is not None
        and (last_high >= nearest_res["low"] - atr * 0.30)
        and last_close <= nearest_res["high"] + atr * 0.15
        and (is_bear_bar or upper_wick_ratio >= 0.35)
    )

    if bull_breakout:
        setup_type = "BREAKOUT_LONG"
        setup_label = "Bullish Resistance Breakout"
        badge = "BO+"
        badge_tone = "bull"
        direction = 1
        anchor_zone = nearest_res
        journal_setup_hint = "Breakout"
        checklist = [
            {
                "passed": True,
                "label": f"Close broke resistance ({_format_price(sym, nearest_res['mid'])})",
            },
            {
                "passed": bool(body_ratio >= 0.50 and is_bull_bar),
                "label": f"Conviction candle body ({int(round(body_ratio * 100))}% of range)",
            },
            {
                "passed": bool(trend_bull),
                "label": "EMA 20 > EMA 50 bullish trend structure",
            },
            {
                "passed": bool(50.0 <= rsi <= 76.0),
                "label": f"RSI(14) momentum healthy ({rsi:.1f})",
            },
            {
                "passed": bool(bar_range >= 0.85 * atr or squeeze_fired),
                "label": "Volatility expansion / squeeze release"
                if squeeze_fired
                else f"Range expansion ({bar_range / atr:.2f}x ATR)",
            },
        ]
    elif bear_breakdown:
        setup_type = "BREAKOUT_SHORT"
        setup_label = "Bearish Support Breakdown"
        badge = "BO-"
        badge_tone = "bear"
        direction = -1
        anchor_zone = nearest_sup
        journal_setup_hint = "Breakout"
        checklist = [
            {
                "passed": True,
                "label": f"Close broke support ({_format_price(sym, nearest_sup['mid'])})",
            },
            {
                "passed": bool(body_ratio >= 0.50 and is_bear_bar),
                "label": f"Conviction candle body ({int(round(body_ratio * 100))}% of range)",
            },
            {
                "passed": bool(trend_bear),
                "label": "EMA 20 < EMA 50 bearish trend structure",
            },
            {
                "passed": bool(24.0 <= rsi <= 50.0),
                "label": f"RSI(14) downside momentum ({rsi:.1f})",
            },
            {
                "passed": bool(bar_range >= 0.85 * atr or squeeze_fired),
                "label": "Volatility expansion / squeeze release"
                if squeeze_fired
                else f"Range expansion ({bar_range / atr:.2f}x ATR)",
            },
        ]
    elif bull_retest:
        setup_type = "RETEST_LONG"
        setup_label = "Bullish Breakout Retest"
        badge = "RET+"
        badge_tone = "bull"
        direction = 1
        journal_setup_hint = "Trend pullback"
        checklist = [
            {
                "passed": True,
                "label": f"Former resistance retested as support ({_format_price(sym, anchor_zone['mid'])})",
            },
            {
                "passed": bool(lower_wick_ratio >= 0.28 or is_bull_bar),
                "label": "Rejection wick / bullish defense at flipped level",
            },
            {
                "passed": bool(trend_bull),
                "label": "EMA 20 > EMA 50 bullish alignment",
            },
            {
                "passed": bool(44.0 <= rsi <= 68.0),
                "label": f"RSI(14) reset for continuation ({rsi:.1f})",
            },
            {
                "passed": bool(anchor_zone.get("touches", 0) >= 2),
                "label": f"Zone validated by {anchor_zone.get('touches', 1)} prior touches",
            },
        ]
    elif bear_retest:
        setup_type = "RETEST_SHORT"
        setup_label = "Bearish Breakdown Retest"
        badge = "RET-"
        badge_tone = "bear"
        direction = -1
        journal_setup_hint = "Trend pullback"
        checklist = [
            {
                "passed": True,
                "label": f"Former support retested as resistance ({_format_price(sym, anchor_zone['mid'])})",
            },
            {
                "passed": bool(upper_wick_ratio >= 0.28 or is_bear_bar),
                "label": "Upper wick rejection / bearish close at flipped level",
            },
            {
                "passed": bool(trend_bear),
                "label": "EMA 20 < EMA 50 bearish alignment",
            },
            {
                "passed": bool(32.0 <= rsi <= 56.0),
                "label": f"RSI(14) reset for continuation ({rsi:.1f})",
            },
            {
                "passed": bool(anchor_zone.get("touches", 0) >= 2),
                "label": f"Zone validated by {anchor_zone.get('touches', 1)} prior touches",
            },
        ]
    elif at_support:
        setup_type = "SUPPORT_BOUNCE"
        setup_label = "Support Zone Bounce"
        badge = "SUP"
        badge_tone = "bull"
        direction = 1
        anchor_zone = nearest_sup
        journal_setup_hint = "Support / resistance bounce"
        checklist = [
            {
                "passed": True,
                "label": f"Testing support zone ({_format_price(sym, nearest_sup['mid'])})",
            },
            {
                "passed": bool(lower_wick_ratio >= 0.30 or is_bull_bar),
                "label": "Bullish rejection wick or green close",
            },
            {
                "passed": bool(nearest_sup.get("touches", 0) >= 2),
                "label": f"Multi-touch demand zone ({nearest_sup.get('touches', 1)} touches)",
            },
            {
                "passed": bool(rsi <= 48.0),
                "label": f"RSI(14) cooled near support ({rsi:.1f})",
            },
            {
                "passed": bool(last_close >= ema200 or trend_bull),
                "label": "Higher-structure trend supports bounce",
            },
        ]
    elif at_resistance:
        setup_type = "RESISTANCE_BOUNCE"
        setup_label = "Resistance Zone Rejection"
        badge = "RES"
        badge_tone = "bear"
        direction = -1
        anchor_zone = nearest_res
        journal_setup_hint = "Support / resistance bounce"
        checklist = [
            {
                "passed": True,
                "label": f"Testing resistance zone ({_format_price(sym, nearest_res['mid'])})",
            },
            {
                "passed": bool(upper_wick_ratio >= 0.30 or is_bear_bar),
                "label": "Upper wick rejection or red close",
            },
            {
                "passed": bool(nearest_res.get("touches", 0) >= 2),
                "label": f"Multi-touch supply zone ({nearest_res.get('touches', 1)} touches)",
            },
            {
                "passed": bool(rsi >= 52.0),
                "label": f"RSI(14) stretched into resistance ({rsi:.1f})",
            },
            {
                "passed": bool(last_close <= ema200 or trend_bear),
                "label": "Higher-structure trend favors rejection",
            },
        ]
    elif squeeze_active and squeeze_bars >= 3:
        setup_type = "VOLATILITY_SQUEEZE"
        setup_label = f"Volatility Squeeze ({squeeze_bars} bars)"
        badge = "SQZ"
        badge_tone = "accent"
        direction = 1 if ema20 >= ema50 else -1
        anchor_zone = nearest_res if direction > 0 else nearest_sup
        journal_setup_hint = "Breakout"
        checklist = [
            {
                "passed": True,
                "label": f"Bollinger Bands compressed inside Keltner ({squeeze_bars} bars)",
            },
            {
                "passed": bool(
                    min(nearest_res["dist_atr"], nearest_sup["dist_atr"]) <= 1.2
                ),
                "label": "Coiled directly beneath/above a key S/R boundary",
            },
            {
                "passed": bool(trend_bull or trend_bear),
                "label": "Directional bias from EMA 20 / EMA 50 slope",
            },
            {
                "passed": bool(40.0 <= rsi <= 60.0),
                "label": f"Neutral RSI(14) ready for impulse ({rsi:.1f})",
            },
            {
                "passed": False,
                "label": "Wait for clean candle close outside S/R trigger",
            },
        ]
    else:
        direction = 1 if trend_bull else (-1 if trend_bear else 0)
        checklist = [
            {
                "passed": bool(trend_bull or trend_bear),
                "label": "EMA 20 / EMA 50 directional alignment",
            },
            {
                "passed": False,
                "label": "Price is mid-range (not at a key S/R level yet)",
            },
            {
                "passed": bool(squeeze_active),
                "label": "Volatility compression (BB inside Keltner)",
            },
            {
                "passed": bool(35.0 <= rsi <= 65.0),
                "label": f"RSI(14) balanced ({rsi:.1f})",
            },
            {
                "passed": False,
                "label": "Wait for S/R test or breakout close before entering",
            },
        ]

    score = sum(1 for item in checklist if item["passed"])
    bias = "BULLISH" if direction > 0 else ("BEARISH" if direction < 0 else "NEUTRAL")

    # Compute reference Entry / Stop-Loss / 2R & 3R Targets
    entry = last_close
    stop_loss = 0.0
    target_2r = 0.0
    target_3r = 0.0
    rr_ratio = 2.0

    if direction != 0:
        if direction > 0:
            struct_stop = (anchor_zone["low"] - atr * 0.45) if anchor_zone else (entry - atr * 1.25)
            stop_loss = min(entry - atr * 0.75, struct_stop)
            risk = max(entry - stop_loss, atr * 0.5)
            stop_loss = entry - risk
            target_2r = entry + 2.0 * risk
            target_3r = entry + 3.0 * risk
            if nearest_res and nearest_res["low"] > entry + risk * 0.6:
                avail_rr = (nearest_res["low"] - entry) / risk
                rr_ratio = round(min(3.0, max(1.0, avail_rr)), 2)
        else:
            struct_stop = (anchor_zone["high"] + atr * 0.45) if anchor_zone else (entry + atr * 1.25)
            stop_loss = max(entry + atr * 0.75, struct_stop)
            risk = max(stop_loss - entry, atr * 0.5)
            stop_loss = entry + risk
            target_2r = entry - 2.0 * risk
            target_3r = entry - 3.0 * risk
            if nearest_sup and nearest_sup["high"] < entry - risk * 0.6:
                avail_rr = (entry - nearest_sup["high"]) / risk
                rr_ratio = round(min(3.0, max(1.0, avail_rr)), 2)

    if score >= 4:
        summary = f"High-confluence {bias.lower()} {setup_label.lower()} ({score}/5 checks passed)."
    elif score == 3:
        summary = f"Developing {bias.lower()} {setup_label.lower()} ({score}/5). Confirm trigger before entry."
    else:
        summary = f"Patience mode ({score}/5): let price reach S/R ({_format_price(sym, nearest_sup['mid'])} / {_format_price(sym, nearest_res['mid'])})."

    return {
        "symbol": sym,
        "timeframe": tf,
        "has_data": True,
        "bias": bias,
        "direction": direction,
        "setup_type": setup_type,
        "setup_label": setup_label,
        "badge": badge,
        "badge_tone": badge_tone,
        "score": int(score),
        "max_score": 5,
        "checklist": checklist,
        "sr_zones": sr_zones,
        "entry": round(entry, 6),
        "stop_loss": round(stop_loss, 6),
        "target_2r": round(target_2r, 6),
        "target_3r": round(target_3r, 6),
        "entry_text": _format_price(sym, entry),
        "stop_text": _format_price(sym, stop_loss),
        "target_2r_text": _format_price(sym, target_2r),
        "target_3r_text": _format_price(sym, target_3r),
        "rr_ratio": round(rr_ratio, 2),
        "atr": round(atr, 6),
        "rsi": rsi,
        "ema20": round(ema20, 6),
        "ema50": round(ema50, 6),
        "ema200": round(ema200, 6),
        "squeeze_active": squeeze_active,
        "squeeze_bars": int(squeeze_bars),
        "summary": summary,
        "journal_setup_hint": journal_setup_hint,
    }

