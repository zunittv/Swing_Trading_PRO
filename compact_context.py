from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
import calendar
import math

import numpy as np
import pandas as pd

from inverse_chart import load_chart_frame
from market_data import normalize_symbol


def _num(v: Any, default: float = 0.0) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except Exception:
        return default


def _clamp(v: float, lo: float, hi: float) -> float:
    return float(max(lo, min(hi, v)))


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    last = date(year, month, calendar.monthrange(year, month)[1])
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _easter_sunday(year: int) -> date:
    # Anonymous Gregorian algorithm.
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _observed(d: date) -> date:
    if d.weekday() == 5:  # Saturday -> Friday
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday
        return d + timedelta(days=1)
    return d


def nyse_holidays(year: int) -> list[dict[str, Any]]:
    holidays: list[tuple[date, str]] = [
        (_observed(date(year, 1, 1)), "New Year's Day"),
        (_nth_weekday(year, 1, 0, 3), "Martin Luther King Jr. Day"),
        (_nth_weekday(year, 2, 0, 3), "Presidents Day"),
        (_easter_sunday(year) - timedelta(days=2), "Good Friday"),
        (_last_weekday(year, 5, 0), "Memorial Day"),
        (_observed(date(year, 6, 19)), "Juneteenth"),
        (_observed(date(year, 7, 4)), "Independence Day"),
        (_nth_weekday(year, 9, 0, 1), "Labor Day"),
        (_nth_weekday(year, 11, 3, 4), "Thanksgiving"),
        (_observed(date(year, 12, 25)), "Christmas Day"),
    ]
    out = []
    for d, name in holidays:
        long_weekend = d.weekday() in (0, 4)
        shortened_week = long_weekend or name == "Thanksgiving"
        note = ""
        if name == "Thanksgiving":
            note = "Holiday-shortened U.S. week; the Friday after Thanksgiving is commonly an early-close session."
        elif long_weekend:
            note = "U.S. equity/options market closure creates a three-day weekend."
        out.append({
            "date": d.isoformat(), "name": name, "weekday": d.strftime("%A"),
            "long_weekend": long_weekend, "shortened_week": shortened_week, "note": note,
        })
    return sorted(out, key=lambda x: x["date"])


def holiday_timing(now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    today = now.date()
    rows: list[dict[str, Any]] = []
    for y in range(today.year - 1, today.year + 2):
        rows.extend(nyse_holidays(y))
    parsed = sorted([(date.fromisoformat(r["date"]), r) for r in rows], key=lambda x: x[0])
    upcoming = [(d, r) for d, r in parsed if d >= today]
    previous = [(d, r) for d, r in parsed if d < today]
    next_d, next_r = upcoming[0] if upcoming else (None, None)
    prev_d, prev_r = previous[-1] if previous else (None, None)

    days_to = (next_d - today).days if next_d else None
    # Count normal weekdays before the closure, excluding the closure itself.
    trading_days = None
    if next_d:
        d = today
        count = 0
        closure_dates = {pd_ for pd_, _ in parsed}
        while d < next_d:
            if d.weekday() < 5 and d not in closure_dates:
                count += 1
            d += timedelta(days=1)
        trading_days = count

    risk = 0.0
    label = "NORMAL CALENDAR"
    if next_r and trading_days is not None:
        if trading_days <= 1:
            risk = 75.0 if next_r.get("shortened_week") else 65.0
            label = "HOLIDAY / LIQUIDITY RISK NOW"
        elif trading_days <= 2:
            risk = 55.0
            label = "HOLIDAY APPROACHING"
        elif trading_days <= 4:
            risk = 35.0
            label = "HOLIDAY WEEK AHEAD"
    if prev_d and (today - prev_d).days <= 1:
        risk = max(risk, 45.0)
        label = "POST-HOLIDAY LIQUIDITY NORMALIZATION"

    return {
        "available": True,
        "label": label,
        "liquidity_risk_score": round(risk, 1),
        "next_holiday": next_r,
        "days_to_next_holiday": days_to,
        "trading_days_to_next_holiday": trading_days,
        "previous_holiday": prev_r,
        "upcoming": [r for _, r in upcoming[:6]],
        "method_note": "Calendar timing is based on regular NYSE full-day closures; unscheduled closures and special sessions require separate confirmation.",
    }


def _flatten_daily(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    x = frame.copy()
    if isinstance(x.columns, pd.MultiIndex):
        x.columns = x.columns.get_level_values(0)
    if "Close" not in x.columns:
        return pd.DataFrame()
    x["Close"] = pd.to_numeric(x["Close"], errors="coerce")
    x = x.dropna(subset=["Close"])
    return x


def analyze_seasonal_timing(ticker: str, now: datetime | None = None) -> dict[str, Any]:
    ticker = normalize_symbol(ticker)
    now = now or datetime.now()
    holiday = holiday_timing(now)
    try:
        daily = _flatten_daily(load_chart_frame(ticker, "1d", period="5y", include_extended=False))
    except Exception as exc:
        return {
            "available": False, "ticker": ticker, "reason": f"{type(exc).__name__}: {exc}",
            "holiday": holiday, "directional_score": 0.0,
        }
    if len(daily) < 40:
        return {"available": False, "ticker": ticker, "reason": "Insufficient daily history", "holiday": holiday, "directional_score": 0.0}

    close = daily["Close"].astype(float)
    daily_ret = close.pct_change() * 100.0
    idx = pd.DatetimeIndex(daily.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    tmp = pd.DataFrame({"close": close.to_numpy(), "daily_ret": daily_ret.to_numpy()}, index=idx)
    tmp = tmp.dropna(subset=["close"])

    month_last = tmp["close"].groupby(tmp.index.to_period("M")).last()
    monthly_ret = month_last.pct_change() * 100.0
    monthly_rows = []
    for month in range(1, 13):
        vals = monthly_ret[[p.month == month for p in monthly_ret.index]].dropna().to_numpy(dtype=float)
        if len(vals):
            monthly_rows.append({
                "month": month, "month_name": calendar.month_abbr[month], "samples": int(len(vals)),
                "avg_return_pct": round(float(np.mean(vals)), 2),
                "median_return_pct": round(float(np.median(vals)), 2),
                "positive_rate_pct": round(float(np.mean(vals > 0) * 100.0), 1),
            })
        else:
            monthly_rows.append({"month": month, "month_name": calendar.month_abbr[month], "samples": 0, "avg_return_pct": 0.0, "median_return_pct": 0.0, "positive_rate_pct": 50.0})

    current_month = next((r for r in monthly_rows if r["month"] == now.month), monthly_rows[now.month - 1])
    weekday_rows = []
    dr = tmp["daily_ret"].dropna()
    for wd in range(5):
        vals = dr[dr.index.weekday == wd].to_numpy(dtype=float)
        weekday_rows.append({
            "weekday": calendar.day_name[wd], "samples": int(len(vals)),
            "avg_return_pct": round(float(np.mean(vals)), 3) if len(vals) else 0.0,
            "positive_rate_pct": round(float(np.mean(vals > 0) * 100.0), 1) if len(vals) else 50.0,
        })
    current_wd = next((r for r in weekday_rows if r["weekday"] == now.strftime("%A")), None)

    m_avg = _num(current_month.get("avg_return_pct"))
    m_win = _num(current_month.get("positive_rate_pct"), 50.0)
    wd_avg = _num((current_wd or {}).get("avg_return_pct"))
    wd_win = _num((current_wd or {}).get("positive_rate_pct"), 50.0)
    directional = _clamp(m_avg * 12.0 + (m_win - 50.0) * 1.15 + wd_avg * 18.0 + (wd_win - 50.0) * 0.35, -100.0, 100.0)
    quality = _clamp(min(100.0, current_month.get("samples", 0) * 10.0) * 0.6 + min(100.0, (current_wd or {}).get("samples", 0) / 2.0) * 0.4, 0.0, 100.0)
    label = "BULLISH SEASONAL TILT" if directional >= 20 else "BEARISH SEASONAL TILT" if directional <= -20 else "NEUTRAL / MIXED SEASONALITY"
    return {
        "available": True, "ticker": ticker, "label": label,
        "directional_score": round(directional, 1), "quality_score": round(quality, 1),
        "current_month": current_month, "current_weekday": current_wd,
        "monthly_profile": monthly_rows, "weekday_profile": weekday_rows,
        "history_start": pd.Timestamp(tmp.index.min()).date().isoformat(),
        "history_end": pd.Timestamp(tmp.index.max()).date().isoformat(),
        "holiday": holiday,
        "method_note": "Seasonality uses the ticker's own historical daily closes. It describes recurring calendar tendencies, not a forecast. Holiday timing is a liquidity/risk context, not a directional signal.",
    }


def infer_options_positioning(analysis: dict, seasonality: dict | None = None, public_snapshot: dict | None = None) -> dict[str, Any]:
    """Infer directional option *demand style* from non-option context.

    This is intentionally separate from observed OPRA trade-vs-NBBO flow. It does
    not claim that calls/puts were actually bought or sold.
    """
    seasonality = seasonality or analysis.get("seasonality") or {}
    mtf = analysis.get("mtf") or {}
    vp = analysis.get("volume_pressure") or {}
    news = analysis.get("news") or {}
    earnings = analysis.get("earnings") or {}
    options = analysis.get("options") or {}
    gex = analysis.get("gex") or {}
    macro = analysis.get("macro") or {}

    alignment = _clamp((_num(mtf.get("alignment_score"), 50.0) - 50.0) / 50.0, -1.0, 1.0)
    pressures = [_num(v.get("pressure_score")) for v in vp.values() if isinstance(v, dict) and v.get("available", True)]
    pressure = _clamp((float(np.mean(pressures)) if pressures else 0.0) / 100.0, -1.0, 1.0)
    news_dir = _clamp(_num(news.get("shock_score")) / 100.0, -1.0, 1.0)
    seasonal = _clamp(_num(seasonality.get("directional_score")) / 100.0, -1.0, 1.0)

    participation = 0.0
    call_vol = put_vol = 0.0
    if isinstance(public_snapshot, dict):
        call_vol = _num(public_snapshot.get("call_volume"))
        put_vol = _num(public_snapshot.get("put_volume"))
        denom = call_vol + put_vol
        if denom > 0:
            participation = _clamp((call_vol - put_vol) / denom, -1.0, 1.0)

    directional = _clamp(0.38 * alignment + 0.30 * pressure + 0.14 * news_dir + 0.10 * seasonal + 0.08 * participation, -1.0, 1.0)
    bull_prob = _clamp(0.5 + directional * 0.45, 0.05, 0.95)
    bear_prob = 1.0 - bull_prob

    news_risk = _clamp(_num(news.get("risk_score")) / 100.0, 0.0, 1.0)
    days_to_earn = _num(earnings.get("days_to_earnings"), 999.0)
    earnings_risk = 1.0 if 0 <= days_to_earn <= 2 else 0.75 if days_to_earn <= 5 else 0.35 if days_to_earn <= 10 else 0.0
    macro_days = _num(macro.get("days_to_next_event"), 999.0)
    macro_risk = 0.8 if 0 <= macro_days <= 1 else 0.5 if macro_days <= 3 else 0.0
    holiday = seasonality.get("holiday") or {}
    holiday_risk = _clamp(_num(holiday.get("liquidity_risk_score")) / 100.0, 0.0, 1.0)
    implied_move = _clamp(_num(options.get("implied_move_pct")) / 12.0, 0.0, 1.0)
    regime = str(gex.get("regime") or "").lower()
    gamma_amplification = 1.0 if "negative" in regime or "short" in regime or "ampl" in regime else 0.0

    event_risk = max(news_risk, earnings_risk, macro_risk, holiday_risk * 0.55)
    premium_buy = _clamp(0.30 + 0.34 * event_risk + 0.18 * implied_move + 0.10 * abs(directional) + 0.08 * gamma_amplification, 0.20, 0.85)
    premium_sell = 1.0 - premium_buy

    buckets = {
        "Inferred call buying": bull_prob * premium_buy,
        "Inferred put selling": bull_prob * premium_sell,
        "Inferred put buying": bear_prob * premium_buy,
        "Inferred call selling": bear_prob * premium_sell,
    }
    total = sum(buckets.values()) or 1.0
    buckets = {k: round(v / total * 100.0, 1) for k, v in buckets.items()}
    confidence_inputs = 2 + len(pressures) + int(bool(news)) + int(bool(seasonality.get("available"))) + int(bool(gex.get("available"))) + int(call_vol + put_vol > 0)
    confidence = _clamp(35.0 + min(55.0, confidence_inputs * 7.0), 0.0, 90.0)

    return {
        "available": True,
        "directional_score": round(directional * 100.0, 1),
        "bullish_probability": round(bull_prob * 100.0, 1),
        "bearish_probability": round(bear_prob * 100.0, 1),
        "premium_buying_propensity": round(premium_buy * 100.0, 1),
        "premium_selling_propensity": round(premium_sell * 100.0, 1),
        "buckets": buckets,
        "confidence": round(confidence, 1),
        "label": "BULLISH OPTIONS-SENTIMENT INFERENCE" if directional >= 0.18 else "BEARISH OPTIONS-SENTIMENT INFERENCE" if directional <= -0.18 else "MIXED OPTIONS-SENTIMENT INFERENCE",
        "inputs": {
            "MTF technical alignment": round(alignment * 100.0, 1),
            "Volume Pressure": round(pressure * 100.0, 1),
            "News/catalyst direction": round(news_dir * 100.0, 1),
            "Seasonality": round(seasonal * 100.0, 1),
            "Call-vs-put participation tilt": round(participation * 100.0, 1),
            "Event/holiday uncertainty": round(event_risk * 100.0, 1),
        },
        "method_note": "Sentiment-implied option positioning only. Bullish context is allocated between call buying and put selling; bearish context between put buying and call selling. The buy-vs-sell split uses event/volatility risk. This is not observed options flow and cannot identify opening/closing trades or dealer inventory.",
    }


def _normal_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _bs_gamma(spot: float, strike: float, iv: float, years: float) -> float:
    """Black-Scholes gamma magnitude. Rates/dividends are intentionally omitted.

    This is used only to shape the *inferred* hedge-pressure curve.  It is not
    presented as an exchange-calibrated Greek when the option chain is absent.
    """
    if spot <= 0 or strike <= 0 or iv <= 0 or years <= 0:
        return 0.0
    root_t = math.sqrt(max(years, 1e-8))
    denom = iv * root_t
    if denom <= 0:
        return 0.0
    d1 = (math.log(spot / strike) + 0.5 * iv * iv * years) / denom
    return _normal_pdf(d1) / (spot * denom)


def _infer_strike_step(spot: float) -> float:
    if spot < 10:
        return 0.25
    if spot < 25:
        return 0.50
    if spot < 100:
        return 1.0
    if spot < 250:
        return 2.5
    if spot < 500:
        return 5.0
    return 10.0


def _round_inferred_strike(price: float, spot: float) -> float:
    step = _infer_strike_step(spot)
    return round(round(price / step) * step, 4)


def _chart_lvn_levels(analysis: dict, max_nodes: int = 5) -> list[dict[str, Any]]:
    """Estimate recent low-volume nodes from the compact chart's own bars.

    This is deliberately called an *estimated* LVN because it is built from the
    selected chart timeframe, not a full exchange volume-at-price feed.
    """
    rows = analysis.get("chart_rows") or []
    if len(rows) < 20:
        return []
    prices, volumes = [], []
    for row in rows[-120:]:
        h = _num(row.get("high")); l = _num(row.get("low")); c = _num(row.get("close")); v = max(0.0, _num(row.get("volume")))
        p = (h + l + c) / 3.0 if h > 0 and l > 0 and c > 0 else c
        if p > 0 and v > 0:
            prices.append(p); volumes.append(v)
    if len(prices) < 15 or max(prices) <= min(prices):
        return []
    bins = int(max(12, min(30, round(math.sqrt(len(prices)) * 2.2))))
    hist, edges = np.histogram(np.asarray(prices), bins=bins, weights=np.asarray(volumes))
    if not np.any(hist > 0):
        return []
    positive = hist[hist > 0]
    threshold = float(np.quantile(positive, 0.35)) if len(positive) else 0.0
    max_h = float(np.max(hist)) or 1.0
    spot = _num(analysis.get("price"))
    nodes = []
    for i in range(1, len(hist) - 1):
        h = float(hist[i])
        if h <= threshold and h <= float(hist[i - 1]) and h <= float(hist[i + 1]):
            center = float((edges[i] + edges[i + 1]) / 2.0)
            strength = _clamp((1.0 - h / max_h) * 100.0, 0.0, 100.0)
            nodes.append({
                "price": center,
                "source": f"Estimated LVN · {analysis.get('chart_tf','chart')} volume profile",
                "kind": "lvn",
                "strength": strength,
                "distance_pct": ((center / spot - 1.0) * 100.0) if spot > 0 else 0.0,
            })
    nodes.sort(key=lambda r: (-_num(r.get("strength")), abs(_num(r.get("distance_pct")))))
    return nodes[:max_nodes]


def _squeeze_levels(analysis: dict) -> dict[str, Any]:
    rows = analysis.get("chart_rows") or []
    if len(rows) < 24:
        return {"available": False}
    close = pd.Series([_num(r.get("close")) for r in rows[-80:]], dtype=float)
    high = pd.Series([_num(r.get("high")) for r in rows[-80:]], dtype=float)
    low = pd.Series([_num(r.get("low")) for r in rows[-80:]], dtype=float)
    close = close.replace(0, np.nan).dropna()
    if len(close) < 24:
        return {"available": False}
    high = high.iloc[-len(close):].reset_index(drop=True); low = low.iloc[-len(close):].reset_index(drop=True); close = close.reset_index(drop=True)
    basis = float(close.iloc[-20:].mean())
    std = float(close.iloc[-20:].std(ddof=0))
    prev = close.shift(1)
    tr = pd.concat([(high - low).abs(), (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)
    atr = float(tr.iloc[-14:].mean()) if tr.notna().any() else 0.0
    bb_upper = basis + 2.0 * std; bb_lower = basis - 2.0 * std
    kc_upper = basis + 1.5 * atr; kc_lower = basis - 1.5 * atr
    bb_width = max(0.0, bb_upper - bb_lower)
    kc_width = max(1e-9, kc_upper - kc_lower)
    ratio = bb_width / kc_width
    return {
        "available": True,
        "active": bool(ratio <= 1.0),
        "ratio": round(ratio, 3),
        "basis": basis,
        "upper": bb_upper,
        "lower": bb_lower,
        "atr": atr,
        "source": "20-bar Bollinger width vs 14-bar ATR Keltner proxy",
    }


def _infer_base_iv_pct(analysis: dict, dte_days: int) -> float:
    options = analysis.get("options") or {}
    implied_move_pct = abs(_num(options.get("implied_move_pct")))
    if implied_move_pct > 0 and dte_days > 0:
        # Rough one-standard-deviation conversion.  This is only a starting
        # assumption for the inferred curve and is shown as editable in the UI.
        iv = implied_move_pct / 100.0 / math.sqrt(max(dte_days, 1) / 365.0)
        return round(_clamp(iv * 100.0, 10.0, 180.0), 1)
    return 35.0


def _strike_anchors(analysis: dict) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    spot = _num(analysis.get("price"))
    if spot <= 0:
        return [], {"available": False}
    raw: list[dict[str, Any]] = []

    gx = analysis.get("gex") or {}
    gex_fields = [
        ("call_wall", "GEX call wall", "call", 98.0),
        ("put_wall", "GEX put wall", "put", 98.0),
        ("zero_gamma_spot", "Zero gamma", "both", 88.0),
        ("gamma_magnet", "Gamma magnet", "both", 82.0),
        ("hedge_balance_spot", "Dealer hedge balance", "both", 78.0),
    ]
    if gx.get("available"):
        for key, label, side, strength in gex_fields:
            p = _num(gx.get(key))
            if p > 0:
                raw.append({"price": p, "source": label, "kind": "gex", "side": side, "strength": strength})

    for c in analysis.get("clusters") or []:
        p = _num(c.get("price"))
        if p <= 0:
            continue
        kinds = {str(k).lower() for k in (c.get("kinds") or [])}
        effect = str(c.get("effect") or "")
        sources = " · ".join((c.get("sources") or [])[:3])
        is_stack = bool(kinds.intersection({"cascade_stop", "cascade_pressure", "conversion"})) or "conversion" in sources.lower()
        if not is_stack:
            continue
        if "BUY" in effect:
            side = "put"
        elif "SELL" in effect:
            side = "call"
        else:
            side = "both"
        raw.append({
            "price": p,
            "source": f"Stack conversion · {sources or effect}",
            "kind": "stack_conversion",
            "side": side,
            "strength": _clamp(55.0 + _num(c.get("weight")) * 7.0, 45.0, 95.0),
        })

    chart_ctx = analysis.get("chart_pressure_context") or {}
    if chart_ctx.get("available"):
        # Use the exact same LVN grid the user sees. Keep local bars and full MTF evidence distinct.
        lvns = [{"price": r["price"], "source": "Estimated LVN · displayed chart bars", "strength": 100*r["contrast"]} for r in chart_ctx.get("lvns", [])[:5]]
        for r in sorted(chart_ctx.get("stacks", []), key=lambda x: max(x.get("buy_pressure",0),x.get("sell_pressure",0)), reverse=True)[:5]:
            p = _num(r.get("price"))
            if p > 0:
                raw.append({"price":p,"source":"Bar stop/TP cluster · "+str(r.get("effect","")),"kind":"bar_stack","side":"call" if p>=spot else "put","strength":55.0})
    else:
        lvns = _chart_lvn_levels(analysis)
    for node in lvns:
        p = _num(node.get("price"))
        raw.append({
            "price": p,
            "source": str(node.get("source")),
            "kind": "lvn",
            "side": "call" if p >= spot else "put",
            "strength": _clamp(_num(node.get("strength")), 45.0, 90.0),
        })

    squeeze = _squeeze_levels(analysis)
    if squeeze.get("available"):
        raw.extend([
            {"price": _num(squeeze.get("upper")), "source": "Squeeze upper boundary", "kind": "squeeze", "side": "call", "strength": 78.0 if squeeze.get("active") else 58.0},
            {"price": _num(squeeze.get("lower")), "source": "Squeeze lower boundary", "kind": "squeeze", "side": "put", "strength": 78.0 if squeeze.get("active") else 58.0},
        ])

    opt = analysis.get("options") or {}
    if opt.get("available"):
        lo = _num(opt.get("implied_low")); hi = _num(opt.get("implied_high"))
        if lo > 0: raw.append({"price": lo, "source": "Options implied low", "kind": "implied_move", "side": "put", "strength": 60.0})
        if hi > 0: raw.append({"price": hi, "source": "Options implied high", "kind": "implied_move", "side": "call", "strength": 60.0})

    # Always retain ATM as an anchor because inferred gamma is otherwise poorly
    # constrained when no structural level is near spot.
    raw.append({"price": spot, "source": "Spot / ATM anchor", "kind": "atm", "side": "both", "strength": 72.0})

    # Merge sources that round to the same plausible strike increment.  These are
    # *modeled strike anchors*, not claims that a listed contract exists there.
    merged: dict[float, dict[str, Any]] = {}
    for row in raw:
        p = _num(row.get("price"))
        if p <= 0 or abs(p / spot - 1.0) > 0.30:
            continue
        strike = _round_inferred_strike(p, spot)
        item = merged.setdefault(strike, {"strike": strike, "sources": [], "kinds": [], "strength": 0.0, "call_affinity": 0.0, "put_affinity": 0.0})
        item["sources"].append(str(row.get("source")))
        item["kinds"].append(str(row.get("kind")))
        s = _num(row.get("strength"), 50.0)
        item["strength"] = max(item["strength"], s)
        side = str(row.get("side") or "both")
        if side in {"call", "both"}: item["call_affinity"] += s
        if side in {"put", "both"}: item["put_affinity"] += s

    anchors = list(merged.values())
    for item in anchors:
        item["sources"] = list(dict.fromkeys(item["sources"]))
        item["kinds"] = list(dict.fromkeys(item["kinds"]))
        item["distance_pct"] = round((item["strike"] / spot - 1.0) * 100.0, 2)
        # Distance penalty stops far-away old levels from dominating the strike model.
        penalty = math.exp(-abs(item["distance_pct"]) / 9.0)
        item["call_affinity"] *= penalty
        item["put_affinity"] *= penalty
        item["strength"] = round(item["strength"] * (0.65 + 0.35 * penalty), 1)
    anchors.sort(key=lambda r: (-_num(r.get("strength")), abs(_num(r.get("distance_pct")))))
    return anchors[:10], squeeze


def infer_dealer_hedge_curve(
    analysis: dict,
    positioning: dict,
    *,
    dte_days: int = 21,
    base_iv_pct: float | None = None,
    days_forward: int = 0,
    iv_change_pct: float = 0.0,
) -> dict[str, Any]:
    """Build an assumption-driven dealer hedge-flow curve without a full chain.

    The output is intentionally normalized to a relative hedge-pressure index.
    It infers strike *anchors* from GEX landmarks when present, stack/conversion
    clusters, estimated low-volume nodes and squeeze boundaries.  It then maps
    the sentiment-implied call/put buy/sell mix onto those anchors and uses a
    simple Black-Scholes gamma shape to estimate dealer buy-up/sell-down versus
    sell-up/buy-down pressure across hypothetical underlying prices.

    No inferred strike is presented as an observed listed contract and no
    absolute share inventory is fabricated.
    """
    spot = _num(analysis.get("price"))
    if spot <= 0 or not positioning:
        return {"available": False, "reason": "Price or positioning inference unavailable"}

    dte_days = int(max(1, min(365, dte_days)))
    base_iv_pct = _infer_base_iv_pct(analysis, dte_days) if base_iv_pct is None else float(base_iv_pct)
    base_iv_pct = _clamp(base_iv_pct, 5.0, 250.0)
    days_forward = int(max(0, min(dte_days - 1, days_forward)))
    iv_change_pct = _clamp(iv_change_pct, -80.0, 200.0)
    scenario_iv_pct = _clamp(base_iv_pct * (1.0 + iv_change_pct / 100.0), 3.0, 300.0)
    scenario_dte = max(1, dte_days - days_forward)

    anchors, squeeze = _strike_anchors(analysis)
    if not anchors:
        return {"available": False, "reason": "No structural strike anchors could be inferred"}

    buckets = positioning.get("buckets") or {}
    action_specs = [
        ("Inferred call buying", "CALL", "Customer buys call", +1.0, _num(buckets.get("Inferred call buying"))),
        ("Inferred call selling", "CALL", "Customer sells call", -1.0, _num(buckets.get("Inferred call selling"))),
        ("Inferred put buying", "PUT", "Customer buys put", +1.0, _num(buckets.get("Inferred put buying"))),
        ("Inferred put selling", "PUT", "Customer sells put", -1.0, _num(buckets.get("Inferred put selling"))),
    ]

    inferred_strikes: list[dict[str, Any]] = []
    for bucket_name, option_type, action, hedge_sign, bucket_pct in action_specs:
        if bucket_pct <= 0:
            continue
        scored = []
        for a in anchors:
            dist = _num(a.get("distance_pct"))
            affinity = _num(a.get("call_affinity")) if option_type == "CALL" else _num(a.get("put_affinity"))
            # Calls naturally prefer ATM/above-spot anchors, puts ATM/below; still
            # allow opposite-side ITM strikes at reduced weight.
            sided = 1.0 if (option_type == "CALL" and dist >= -2.0) or (option_type == "PUT" and dist <= 2.0) else 0.42
            proximity = math.exp(-abs(dist) / 8.0)
            score = max(0.001, affinity + _num(a.get("strength")) * 0.35) * sided * (0.55 + 0.45 * proximity)
            scored.append((score, a))
        scored.sort(key=lambda x: x[0], reverse=True)
        chosen = scored[:3]
        denom = sum(s for s, _ in chosen) or 1.0
        for score, a in chosen:
            weight = bucket_pct * score / denom
            inferred_strikes.append({
                "bucket": bucket_name,
                "option_type": option_type,
                "customer_action": action,
                "dealer_option_side": "SHORT" if hedge_sign > 0 else "LONG",
                "dealer_gamma_style": "SHORT GAMMA / amplifying" if hedge_sign > 0 else "LONG GAMMA / stabilizing",
                "hedge_flow_sign": hedge_sign,
                "strike": _num(a.get("strike")),
                "inferred_mix_pct": weight,
                "anchor_strength": _num(a.get("strength")),
                "distance_pct": _num(a.get("distance_pct")),
                "anchor_sources": list(a.get("sources") or []),
                "anchor_kinds": list(a.get("kinds") or []),
            })

    if not inferred_strikes:
        return {"available": False, "reason": "Inferred option mix could not be mapped to strike anchors"}

    # Combine duplicate action/strike rows while preserving source detail.
    grouped: dict[tuple[str, str, float], dict[str, Any]] = {}
    for row in inferred_strikes:
        key = (row["bucket"], row["option_type"], row["strike"])
        if key not in grouped:
            grouped[key] = dict(row)
        else:
            grouped[key]["inferred_mix_pct"] += row["inferred_mix_pct"]
            grouped[key]["anchor_sources"] = list(dict.fromkeys(grouped[key]["anchor_sources"] + row["anchor_sources"]))
            grouped[key]["anchor_kinds"] = list(dict.fromkeys(grouped[key]["anchor_kinds"] + row["anchor_kinds"]))
    inferred_strikes = list(grouped.values())

    atr = _num((analysis.get("risk") or {}).get("atr"))
    squeeze_atr = _num(squeeze.get("atr")) if squeeze.get("available") else 0.0
    width = max(spot * 0.055, atr * 4.0, squeeze_atr * 4.0)
    strike_prices = [_num(r.get("strike")) for r in inferred_strikes]
    lo = max(spot * 0.70, min([spot - width] + strike_prices) - width * 0.22)
    hi = min(spot * 1.30, max([spot + width] + strike_prices) + width * 0.22)
    if hi <= lo:
        lo, hi = spot * 0.94, spot * 1.06
    x_grid = np.linspace(lo, hi, 81)

    base_t = dte_days / 365.0; scen_t = scenario_dte / 365.0
    base_iv = base_iv_pct / 100.0; scen_iv = scenario_iv_pct / 100.0

    base_raw, scen_raw = [], []
    for s in x_grid:
        call_b = put_b = call_s = put_s = 0.0
        for row in inferred_strikes:
            k = _num(row.get("strike")); weight = _num(row.get("inferred_mix_pct")) / 100.0; sign = _num(row.get("hedge_flow_sign"))
            strength = 0.70 + 0.30 * (_num(row.get("anchor_strength")) / 100.0)
            gb = _bs_gamma(float(s), k, base_iv, base_t) * float(s) * weight * sign * strength
            gs = _bs_gamma(float(s), k, scen_iv, scen_t) * float(s) * weight * sign * strength
            if row.get("option_type") == "CALL":
                call_b += gb; call_s += gs
            else:
                put_b += gb; put_s += gs
        base_raw.append((call_b + put_b, call_b, put_b))
        scen_raw.append((call_s + put_s, call_s, put_s))

    scale = max([abs(v) for triple in base_raw + scen_raw for v in triple] or [1.0]) or 1.0
    profile = []
    for s, b, q in zip(x_grid, base_raw, scen_raw):
        profile.append({
            "stock_price": float(s),
            "net_pressure": b[0] / scale * 100.0,
            "call_pressure": b[1] / scale * 100.0,
            "put_pressure": b[2] / scale * 100.0,
            "scenario_net_pressure": q[0] / scale * 100.0,
            "scenario_call_pressure": q[1] / scale * 100.0,
            "scenario_put_pressure": q[2] / scale * 100.0,
        })

    # Read the modeled pressure at current spot and nearest zero crossing so the
    # UI can summarize the inferred regime without inventing absolute shares.
    nearest = min(profile, key=lambda r: abs(_num(r.get("stock_price")) - spot)) if profile else {}
    baseline_spot_pressure = _num(nearest.get("net_pressure"))
    scenario_spot_pressure = _num(nearest.get("scenario_net_pressure"))
    zero_crossings = []
    for a, b in zip(profile[:-1], profile[1:]):
        ya = _num(a.get("net_pressure")); yb = _num(b.get("net_pressure"))
        if ya == 0:
            zero_crossings.append(_num(a.get("stock_price")))
        elif ya * yb < 0:
            xa = _num(a.get("stock_price")); xb = _num(b.get("stock_price"))
            frac = abs(ya) / max(abs(ya) + abs(yb), 1e-9)
            zero_crossings.append(xa + (xb - xa) * frac)
    inferred_balance_spot = min(zero_crossings, key=lambda x: abs(x - spot)) if zero_crossings else 0.0

    # Attach gamma sensitivity at spot for the strike table.
    for row in inferred_strikes:
        k = _num(row.get("strike")); weight = _num(row.get("inferred_mix_pct")) / 100.0; sign = _num(row.get("hedge_flow_sign"))
        row["baseline_gamma_pressure"] = _bs_gamma(spot, k, base_iv, base_t) * spot * weight * sign / scale * 100.0
        row["scenario_gamma_pressure"] = _bs_gamma(spot, k, scen_iv, scen_t) * spot * weight * sign / scale * 100.0
        row["inferred_mix_pct"] = round(_num(row.get("inferred_mix_pct")), 2)
        row["anchor_sources_text"] = " · ".join(row.get("anchor_sources") or [])
        row["confidence_note"] = "Modeled strike anchor — not a confirmed listed contract"
    inferred_strikes.sort(key=lambda r: (-abs(_num(r.get("baseline_gamma_pressure"))), _num(r.get("strike"))))

    return {
        "available": True,
        "profile": profile,
        "strikes": inferred_strikes,
        "anchors": anchors,
        "squeeze": squeeze,
        "base_iv_pct": round(base_iv_pct, 1),
        "scenario_iv_pct": round(scenario_iv_pct, 1),
        "dte_days": dte_days,
        "scenario_dte_days": scenario_dte,
        "days_forward": days_forward,
        "iv_change_pct": round(iv_change_pct, 1),
        "curve_unit": "relative hedge-pressure index",
        "baseline_spot_pressure": round(baseline_spot_pressure, 2),
        "scenario_spot_pressure": round(scenario_spot_pressure, 2),
        "inferred_balance_spot": round(inferred_balance_spot, 4) if inferred_balance_spot > 0 else 0.0,
        "method_note": (
            "Inference only. Strike anchors come from available GEX landmarks, stack/conversion clusters, "
            "estimated low-volume nodes, squeeze boundaries and implied-move levels. The curve maps the "
            "sentiment-implied call/put buy/sell mix onto those anchors and uses a Black-Scholes gamma "
            "shape to compare baseline versus time-decay/IV scenarios. Positive pressure means modeled "
            "dealer buy-up/sell-down behavior; negative means modeled sell-up/buy-down behavior. Absolute "
            "dealer shares, true strike OI, opening/closing status, charm and vanna are not inferred."
        ),
    }
