from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Any
import time

import numpy as np
import pandas as pd
import market_data as yf
try:
    from premium_market_data import massive_gc_volume_confirmation
except Exception:
    def massive_gc_volume_confirmation(*args, **kwargs): return {"available": False}

NY = ZoneInfo("America/New_York")
SUPPORTED_TIMEFRAMES = ["1m", "5m", "10m", "15m", "30m", "1h", "4h", "1D"]
MAJOR_TIMEFRAMES = {"1h", "4h", "1D"}
MINOR_TIMEFRAMES = {"1m", "5m", "10m", "15m", "30m"}

_HISTORY_CACHE: dict[tuple[str, str], tuple[float, pd.DataFrame]] = {}

def _cached_history(ticker: str, bucket: str, ttl_seconds: float, loader) -> pd.DataFrame:
    key = (str(ticker or "").upper().strip(), str(bucket))
    cached = _HISTORY_CACHE.get(key)
    if cached and time.time() - cached[0] <= max(1.0, float(ttl_seconds)):
        return cached[1].copy()
    fresh = loader()
    if fresh is not None and not fresh.empty:
        _HISTORY_CACHE[key] = (time.time(), fresh.copy())
        return fresh.copy()
    # A short provider outage should not blank the live tracker. Reuse the last
    # real frame, but never synthesize bars.
    if cached:
        return cached[1].copy()
    return pd.DataFrame()


def _flat(df: pd.DataFrame, ticker: str = "") -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        try:
            if ticker and ticker in set(map(str, out.columns.get_level_values(0))):
                out = out[ticker]
            elif ticker and ticker in set(map(str, out.columns.get_level_values(1))):
                out = out.xs(ticker, axis=1, level=1, drop_level=True)
            else:
                out.columns = out.columns.get_level_values(0)
        except Exception:
            out.columns = [str(c[0]) if isinstance(c, tuple) else str(c) for c in out.columns]
    needed = ["Open", "High", "Low", "Close", "Volume"]
    if not all(c in out.columns for c in needed):
        return pd.DataFrame()
    out = out[needed].copy()
    for c in needed:
        out[c] = pd.to_numeric(out[c], errors="coerce")
    out = out.dropna(subset=["Open", "High", "Low", "Close"])
    if out.empty:
        return out
    idx = pd.DatetimeIndex(out.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    out.index = idx.tz_convert(NY)
    return out.sort_index()


def _download_1m(ticker: str) -> pd.DataFrame:
    def _load():
        try:
            return _flat(yf.download(
                ticker, period="7d", interval="1m", auto_adjust=True,
                progress=False, threads=False, prepost=True,
            ), ticker)
        except Exception:
            return pd.DataFrame()
    # Live price refresh can be sub-10s while the structural 1m frame is reused briefly.
    return _cached_history(ticker, "1m", 8.0, _load)


def _download_1h(ticker: str) -> pd.DataFrame:
    def _load():
        end = datetime.now(NY)
        start = end - timedelta(days=58)
        try:
            return _flat(yf.download(
                ticker, start=start, end=end + timedelta(hours=1), interval="1h",
                auto_adjust=True, progress=False, threads=False, prepost=True,
            ), ticker)
        except Exception:
            return pd.DataFrame()
    return _cached_history(ticker, "1h", 45.0, _load)


def _download_1d(ticker: str) -> pd.DataFrame:
    def _load():
        try:
            return _flat(yf.download(
                ticker, period="1y", interval="1d", auto_adjust=True,
                progress=False, threads=False, prepost=False,
            ), ticker)
        except Exception:
            return pd.DataFrame()
    return _cached_history(ticker, "1d", 180.0, _load)


def _resample(base: pd.DataFrame, rule: str, offset: str | None = None) -> pd.DataFrame:
    if base.empty:
        return base
    kwargs: dict[str, Any] = {"origin": "start_day"}
    if offset:
        kwargs["offset"] = offset
    return base.resample(rule, **kwargs).agg({
        "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
    }).dropna(subset=["Open", "High", "Low", "Close"])


def _frame_for_tf(tf: str, one_minute: pd.DataFrame, one_hour: pd.DataFrame, daily: pd.DataFrame) -> pd.DataFrame:
    if tf == "1m":
        return one_minute
    if tf == "5m":
        return _resample(one_minute, "5min", "4h")
    if tf == "10m":
        return _resample(one_minute, "10min", "4h")
    if tf == "15m":
        return _resample(one_minute, "15min", "4h")
    if tf == "30m":
        return _resample(one_minute, "30min", "4h")
    if tf == "1h":
        return one_hour
    if tf == "4h":
        return _resample(one_hour, "4h", "4h")
    if tf == "1D":
        return daily
    return pd.DataFrame()


def _bar_end(index_value: pd.Timestamp, tf: str) -> pd.Timestamp:
    minutes = {"1m": 1, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "1h": 60, "4h": 240}
    ts = pd.Timestamp(index_value)
    if tf == "1D":
        return ts.normalize() + pd.Timedelta(hours=20)
    return ts + pd.Timedelta(minutes=minutes.get(tf, 1))


def _pivot_closes(frame: pd.DataFrame, current_pos: int, entry: float) -> tuple[float | None, float | None]:
    """Most-recent qualifying close high/low before a cohort entry."""
    if current_pos <= 0:
        return None, None
    hist = frame.iloc[:current_pos].tail(30)
    closes = hist["Close"].astype(float).to_numpy()
    if len(closes) == 0:
        return None, None

    highs: list[tuple[int, float]] = []
    lows: list[tuple[int, float]] = []
    for i in range(1, len(closes) - 1):
        if closes[i] >= closes[i - 1] and closes[i] >= closes[i + 1]:
            highs.append((i, float(closes[i])))
        if closes[i] <= closes[i - 1] and closes[i] <= closes[i + 1]:
            lows.append((i, float(closes[i])))

    high = next((v for _, v in reversed(highs) if v > entry), None)
    low = next((v for _, v in reversed(lows) if v < entry), None)
    if high is None:
        candidates = [float(v) for v in closes[-12:] if float(v) > entry]
        high = max(candidates) if candidates else None
    if low is None:
        candidates = [float(v) for v in closes[-12:] if float(v) < entry]
        low = min(candidates) if candidates else None
    return high, low


def _micro_volume_zone(one_minute: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp, side: str) -> dict[str, Any] | None:
    if one_minute.empty:
        return None
    x = one_minute[(one_minute.index >= start) & (one_minute.index < end)].copy()
    if x.empty:
        return None
    if side == "SELLER":
        x = x[x["Close"] < x["Open"]]
    else:
        x = x[x["Close"] >= x["Open"]]
    x = x[x["Volume"].fillna(0) > 0]
    if x.empty:
        return None

    price = (x["High"].astype(float) + x["Low"].astype(float) + x["Close"].astype(float)) / 3.0
    volume = x["Volume"].astype(float).clip(lower=0)
    total = float(volume.sum())
    if total <= 0:
        return None
    weighted = float((price * volume).sum() / total)

    lo = float(x["Low"].min())
    hi = float(x["High"].max())
    if hi <= lo:
        return {
            "entry": weighted, "poc": weighted, "range_low": lo, "range_high": hi,
            "volume": total, "bars": int(len(x)), "source": "1m confirmed",
        }
    edges = np.linspace(lo, hi, 13)
    vols = np.zeros(12, dtype=float)
    for (_, row), p, v in zip(x.iterrows(), price.to_numpy(), volume.to_numpy()):
        idx = int(np.clip(np.searchsorted(edges, float(p), side="right") - 1, 0, 11))
        vols[idx] += float(v)
    poc_i = int(np.argmax(vols))
    mids = (edges[:-1] + edges[1:]) / 2.0
    poc = float(mids[poc_i])

    # Majority cluster around POC until 60% of matching-color micro volume is captured.
    selected = {poc_i}
    captured = float(vols[poc_i])
    left, right = poc_i - 1, poc_i + 1
    while captured < total * 0.60 and (left >= 0 or right < len(vols)):
        lv = float(vols[left]) if left >= 0 else -1.0
        rv = float(vols[right]) if right < len(vols) else -1.0
        if rv > lv:
            selected.add(right); captured += max(0.0, rv); right += 1
        else:
            selected.add(left); captured += max(0.0, lv); left -= 1
    zone_low = float(edges[min(selected)])
    zone_high = float(edges[max(selected) + 1])
    entry = (poc + weighted) / 2.0
    return {
        "entry": float(entry), "poc": poc, "weighted_average": weighted,
        "range_low": zone_low, "range_high": zone_high,
        "volume": total, "bars": int(len(x)), "source": "1m confirmed",
    }


def _weighted_band(values: list[float], weights: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    arr = np.array(values, dtype=float)
    w = np.array(weights, dtype=float)
    good = np.isfinite(arr) & np.isfinite(w) & (w > 0)
    arr, w = arr[good], w[good]
    if len(arr) == 0:
        return None
    order = np.argsort(arr)
    arr, w = arr[order], w[order]
    cum = np.cumsum(w) / max(float(w.sum()), 1e-12)
    def q(p: float) -> float:
        return float(arr[min(int(np.searchsorted(cum, p, side="left")), len(arr) - 1)])
    center = float(np.sum(arr * w) / w.sum())
    return {"low": q(0.25), "center": center, "high": q(0.75), "weight": float(w.sum())}


def _proximity_score(a: float | None, b: float | None, tolerance: float) -> float:
    if a is None or b is None or tolerance <= 0:
        return 0.0
    return max(0.0, 1.0 - abs(float(a) - float(b)) / tolerance) * 100.0


def _micro_turn(one_minute: pd.DataFrame) -> dict[str, Any]:
    if one_minute.empty:
        return {"label": "1m unavailable", "green_volume": 0.0, "red_volume": 0.0, "score": 50.0}
    x = one_minute.tail(8)
    green = float(x.loc[x["Close"] >= x["Open"], "Volume"].fillna(0).sum())
    red = float(x.loc[x["Close"] < x["Open"], "Volume"].fillna(0).sum())
    total = green + red
    ratio = green / total if total > 0 else 0.5
    slope = float(x["Close"].iloc[-1] - x["Close"].iloc[0]) if len(x) >= 2 else 0.0
    score = ratio * 70.0 + (30.0 if slope > 0 else 0.0)
    label = "BUY TURN" if score >= 62 else "SELL PRESSURE" if score <= 38 else "BALANCED"
    return {"label": label, "green_volume": green, "red_volume": red, "score": float(score), "slope": slope}



def _atr_value(frame: pd.DataFrame, n: int = 14) -> float:
    if frame is None or frame.empty:
        return 0.0
    h = pd.to_numeric(frame["High"], errors="coerce")
    l = pd.to_numeric(frame["Low"], errors="coerce")
    c = pd.to_numeric(frame["Close"], errors="coerce")
    prev = c.shift(1)
    tr = pd.concat([(h-l).abs(), (h-prev).abs(), (l-prev).abs()], axis=1).max(axis=1)
    val = float(tr.tail(max(n, 5)).mean()) if tr.notna().any() else 0.0
    return val if np.isfinite(val) and val > 0 else 0.0


def _risk_limits(tf: str, frame: pd.DataFrame, cp: float, median_range: float) -> tuple[float, float, float]:
    atr = _atr_value(frame, 14)
    atr_mult = {"1m": 5.0, "5m": 4.8, "10m": 4.6, "15m": 4.5, "30m": 4.2, "1h": 3.2, "4h": 3.6, "1D": 4.2}.get(tf, 4.0)
    pct_cap = {"1m": .025, "5m": .035, "10m": .045, "15m": .05, "30m": .06, "1h": .085, "4h": .13, "1D": .22}.get(tf, .08)
    floor = max(float(median_range or 0.0) * 0.35, abs(cp) * 0.0005, 1e-6)
    vol_cap = max(float(median_range or 0.0) * 4.0, atr * atr_mult, floor * 3.0)
    hard_cap = max(abs(cp) * pct_cap, floor * 3.0)
    max_risk = min(vol_cap, hard_cap) if vol_cap > 0 and hard_cap > 0 else max(vol_cap, hard_cap)
    return atr, floor, max(max_risk, floor * 2.0)


def _nearest_valid_structure(frame: pd.DataFrame, cp: float, side: str, min_dist: float, max_dist: float) -> float | None:
    if frame is None or frame.empty or cp <= 0:
        return None
    x = frame.tail(80)
    closes = pd.to_numeric(x["Close"], errors="coerce").dropna().astype(float).tolist()
    if len(closes) < 3:
        return None
    vals: list[float] = []
    for i in range(1, len(closes)-1):
        v = closes[i]
        if side == "HIGH" and v >= closes[i-1] and v >= closes[i+1]:
            vals.append(v)
        elif side == "LOW" and v <= closes[i-1] and v <= closes[i+1]:
            vals.append(v)
    # Recency-aware: reverse pivots, then recent closes as fallback.
    candidates = list(reversed(vals)) + list(reversed(closes[-30:]))
    valid = []
    for v in candidates:
        dist = (v-cp) if side == "HIGH" else (cp-v)
        if dist >= min_dist and dist <= max_dist:
            valid.append((dist, v))
    if not valid:
        return None
    # Prefer the nearest credible structure; it keeps risk actionable instead of anchoring to an ancient extreme.
    return float(min(valid, key=lambda z: z[0])[1])


def _sanitize_current_structure(tf: str, frame: pd.DataFrame, cp: float, raw_high: float | None, raw_low: float | None, median_range: float) -> dict[str, Any]:
    atr, min_dist, max_dist = _risk_limits(tf, frame, cp, median_range)
    warnings: list[str] = []
    high = float(raw_high) if raw_high is not None else None
    low = float(raw_low) if raw_low is not None else None
    def high_ok(v):
        return v is not None and np.isfinite(v) and v > cp and min_dist <= (v-cp) <= max_dist
    def low_ok(v):
        return v is not None and np.isfinite(v) and 0 < v < cp and min_dist <= (cp-v) <= max_dist
    if not high_ok(high):
        old = high
        high = _nearest_valid_structure(frame, cp, "HIGH", min_dist, max_dist)
        warnings.append("short risk high remapped" if high is not None else "short risk high invalid")
        if old is not None and old <= cp:
            warnings.append("raw short stop was not above price")
    if not low_ok(low):
        old = low
        low = _nearest_valid_structure(frame, cp, "LOW", min_dist, max_dist)
        warnings.append("long risk low remapped" if low is not None else "long risk low invalid")
        if old is not None and old >= cp:
            warnings.append("raw long stop was not below price")
    return {
        "high": high, "low": low, "atr": atr, "min_risk": min_dist, "max_risk": max_dist,
        "high_valid": high_ok(high), "low_valid": low_ok(low), "warnings": warnings,
        "status": "VALID" if high_ok(high) and low_ok(low) else "REMAP / INVALID",
    }

def _analyze_timeframe(
    tf: str,
    frame: pd.DataFrame,
    one_minute: pd.DataFrame,
    current_price: float,
    cohort_bars: int,
) -> dict[str, Any]:
    if frame.empty or len(frame) < 6:
        return {"timeframe": tf, "available": False, "reason": "Not enough bars"}
    x = frame.tail(max(50, cohort_bars + 15)).copy()
    avg_volume = float(x["Volume"].fillna(0).tail(20).mean()) or 1.0
    median_range = float((x["High"] - x["Low"]).abs().tail(20).median()) or max(abs(current_price) * 0.002, 1e-6)
    _atr_now, _min_risk_now, _max_risk_now = _risk_limits(tf, x, float(current_price or x["Close"].iloc[-1]), median_range)
    cohorts: list[dict[str, Any]] = []

    # Use the most recent bars, including the active partial bar when present.
    start_pos = max(1, len(x) - cohort_bars)
    for pos in range(start_pos, len(x)):
        row = x.iloc[pos]
        color = "GREEN" if float(row["Close"]) >= float(row["Open"]) else "RED"
        side = "BUYER" if color == "GREEN" else "SELLER"
        ts = pd.Timestamp(x.index[pos])
        end = _bar_end(ts, tf)
        micro = _micro_volume_zone(one_minute, ts, end, side)
        entry = float(micro["entry"]) if micro else float(row["Close"])
        high_close, low_close = _pivot_closes(x, pos, entry)
        volume = float(row.get("Volume", 0) or 0)
        micro_volume = float(micro.get("volume", 0)) if micro else 0.0
        weight = max(volume, micro_volume, 1.0)
        live_bar = pos == len(x) - 1

        if side == "SELLER" and high_close is not None and float(high_close) > entry:
            risk = float(high_close) - entry
            stop = float(high_close)
            tp = entry - 2.0 * risk
        elif side == "BUYER" and low_close is not None and entry > float(low_close):
            risk = entry - float(low_close)
            stop = float(low_close)
            tp = entry + 2.0 * risk
        else:
            continue

        # Reject structurally implausible cohort risk instead of allowing ancient
        # pivots to create negative or multi-ATR 2R targets on major timeframes.
        _cohort_max_risk = max(_max_risk_now * 2.5, median_range * 10.0)
        if risk < _min_risk_now or risk > _cohort_max_risk or not np.isfinite(tp) or tp <= 0:
            continue

        cohorts.append({
            "timestamp": ts.isoformat(), "timeframe": tf, "color": color, "side": side,
            "entry": entry, "stop": stop, "target_2r": tp, "risk": risk,
            "candle_volume": volume, "volume_multiple": volume / avg_volume if avg_volume else 0.0,
            "weight": weight, "live_bar": live_bar,
            "confirmation_source": micro.get("source") if micro else "timeframe close fallback",
            "micro_poc": micro.get("poc") if micro else None,
            "micro_range_low": micro.get("range_low") if micro else None,
            "micro_range_high": micro.get("range_high") if micro else None,
            "reference_high_close": high_close, "reference_low_close": low_close,
        })

    sellers = [c for c in cohorts if c["side"] == "SELLER"]
    buyers = [c for c in cohorts if c["side"] == "BUYER"]
    seller_tp = _weighted_band([c["target_2r"] for c in sellers], [c["weight"] for c in sellers])
    seller_stop = _weighted_band([c["stop"] for c in sellers], [c["weight"] for c in sellers])
    buyer_tp = _weighted_band([c["target_2r"] for c in buyers], [c["weight"] for c in buyers])
    buyer_stop = _weighted_band([c["stop"] for c in buyers], [c["weight"] for c in buyers])

    # High buyers: recent green cohorts entering in the upper 35% of the recent close range.
    close_low = float(x["Close"].tail(20).min())
    close_high = float(x["Close"].tail(20).max())
    high_cut = close_low + 0.65 * max(close_high - close_low, 1e-9)
    high_buyers = [c for c in buyers if c["entry"] >= high_cut]
    high_buyer_stop = _weighted_band([c["stop"] for c in high_buyers], [c["weight"] for c in high_buyers]) or buyer_stop

    # Low sellers / late shorts: seller cohorts entering in the lower 35% of the recent close range.
    # These traders are especially important on a bounce because their stops become BUY pressure.
    low_cut = close_low + 0.35 * max(close_high - close_low, 1e-9)
    low_sellers = [c for c in sellers if c["entry"] <= low_cut]
    low_seller_entry = _weighted_band([c["entry"] for c in low_sellers], [c["weight"] for c in low_sellers])
    low_seller_stop = _weighted_band([c["stop"] for c in low_sellers], [c["weight"] for c in low_sellers])
    low_seller_tp = _weighted_band([c["target_2r"] for c in low_sellers], [c["weight"] for c in low_sellers])

    # Current structural close lines and exact 2R entry thresholds. A volatility-
    # aware sanity gate remaps stale/remote pivots and refuses impossible targets.
    cp = float(current_price or x["Close"].iloc[-1])
    raw_high, raw_low = _pivot_closes(x, len(x), cp)
    structure = _sanitize_current_structure(tf, x, cp, raw_high, raw_low, median_range)
    high_close = structure.get("high")
    low_close = structure.get("low")
    structure_valid = bool(structure.get("high_valid") and structure.get("low_valid"))

    long_2r_entry = ((float(high_close) + 2.0 * float(low_close)) / 3.0) if structure_valid else None
    short_2r_entry = ((2.0 * float(high_close) + float(low_close)) / 3.0) if structure_valid else None
    rr_change_midpoint = ((float(high_close) + float(low_close)) / 2.0) if structure_valid else None
    current_long_tp = (cp + 2.0 * (cp - float(low_close))) if structure.get("low_valid") else None
    current_short_tp = (cp - 2.0 * (float(high_close) - cp)) if structure.get("high_valid") else None
    # Never display a non-positive target; it has no actionable interpretation.
    if current_short_tp is not None and (not np.isfinite(current_short_tp) or current_short_tp <= 0):
        current_short_tp = None
        structure["warnings"].append("short 2R target rejected as non-positive")
        structure["status"] = "REMAP / INVALID"
    if current_long_tp is not None and (not np.isfinite(current_long_tp) or current_long_tp <= 0):
        current_long_tp = None
        structure["warnings"].append("long 2R target rejected as non-positive")
        structure["status"] = "REMAP / INVALID"

    if not structure_valid:
        rr_state = "STRUCTURE REMAP NEEDED"
    elif cp <= float(long_2r_entry):
        rr_state = "LONG 2R VALUE ZONE"
    elif cp >= float(short_2r_entry):
        rr_state = "SHORT 2R VALUE ZONE"
    else:
        rr_state = "2R NEUTRAL / TRANSITION BAND"

    # Fresh/new seller geometry is only considered valid when both structural
    # sides pass the same sanity checks.
    if not structure_valid:
        new_seller_status = "REMAP / INVALID STRUCTURE"
    elif cp >= float(high_close):
        new_seller_status = "INVALID / ABOVE HIGH CLOSE — REMAP"
    elif cp >= float(short_2r_entry):
        new_seller_status = "NEW 2R SELLER ENTRY AVAILABLE"
    else:
        new_seller_status = "WAIT FOR HIGHER 2R SELL ENTRY"
    current_short_risk = max(float(high_close) - cp, 0.0) if structure.get("high_valid") else 0.0
    current_short_reward_to_low = max(cp - float(low_close), 0.0) if structure.get("low_valid") else 0.0
    current_short_rr_to_low = (
        current_short_reward_to_low / current_short_risk
        if structure_valid and current_short_risk > 0 else None
    )
    new_seller_2r = {
        "entry_2r": None if short_2r_entry is None else float(short_2r_entry),
        "stop": None if high_close is None else float(high_close),
        "target_2r": None if low_close is None else float(low_close),
        "status": new_seller_status,
        "current_rr_to_low": None if current_short_rr_to_low is None else float(current_short_rr_to_low),
        "current_entry": cp,
        "current_stop": None if high_close is None else float(high_close),
        "current_target_2r": None if current_short_tp is None else float(current_short_tp),
    }

    tolerance = max(median_range * (0.75 if tf in MAJOR_TIMEFRAMES else 0.55), abs(cp) * (0.006 if tf in MAJOR_TIMEFRAMES else 0.0035), 1e-6)
    seller_tp_center = seller_tp.get("center") if seller_tp else None
    high_buyer_stop_center = high_buyer_stop.get("center") if high_buyer_stop else None
    convergence_center = None
    if seller_tp_center is not None and high_buyer_stop_center is not None:
        convergence_center = (seller_tp_center + high_buyer_stop_center) / 2.0

    p1 = _proximity_score(seller_tp_center, high_buyer_stop_center, tolerance)
    p2 = _proximity_score(convergence_center, long_2r_entry, tolerance) if convergence_center is not None and long_2r_entry is not None else 0.0
    p3 = _proximity_score(cp, convergence_center, tolerance * 1.5) if convergence_center is not None else 0.0
    micro = _micro_turn(one_minute)

    low_seller_stop_center = low_seller_stop.get("center") if low_seller_stop else None
    low_seller_tp_center = low_seller_tp.get("center") if low_seller_tp else None
    low_seller_entry_center = low_seller_entry.get("center") if low_seller_entry else None
    low_seller_stop_proximity = _proximity_score(cp, low_seller_stop_center, tolerance * 1.5)
    low_seller_tp_proximity = _proximity_score(cp, low_seller_tp_center, tolerance * 1.5)
    fresh_seller_entry_proximity = _proximity_score(cp, short_2r_entry, tolerance * 1.5) if short_2r_entry is not None else 0.0

    seller_weight = float(seller_tp.get("weight", 0.0)) if seller_tp else 0.0
    buyer_stop_weight = float(high_buyer_stop.get("weight", 0.0)) if high_buyer_stop else 0.0
    recent_volume_pressure = min(100.0, ((seller_weight + buyer_stop_weight) / max(avg_volume * 4.0, 1.0)) * 100.0)
    alignment_score = 0.38 * p1 + 0.27 * p2 + 0.18 * p3 + 0.12 * recent_volume_pressure + 0.05 * float(micro["score"])

    expected_spike_zone = None
    expected_spike_strength = 0.0
    if convergence_center is not None:
        expected_spike_zone = {"low": float(convergence_center - tolerance * 0.40), "center": float(convergence_center), "high": float(convergence_center + tolerance * 0.40)}
        expected_spike_strength = float(min(100.0, 0.65 * alignment_score + 0.35 * recent_volume_pressure))

    if convergence_center is None:
        incentive = "INSUFFICIENT COHORTS"
    else:
        cover_buy = seller_weight
        stop_sell = buyer_stop_weight
        new_long_ready = long_2r_entry is not None and _proximity_score(cp, long_2r_entry, tolerance * 1.5) >= 55
        if cover_buy > stop_sell * 1.15 and new_long_ready:
            incentive = "REVERSAL / BUY INCENTIVE BUILDING"
        elif stop_sell > cover_buy * 1.15 and micro["label"] == "SELL PRESSURE":
            incentive = "CONTINUATION / SELL PRESSURE"
        else:
            incentive = "TWO-WAY INCENTIVE FLIP ZONE"

    # Fresh-seller readiness is deliberately separate from the reversal-alignment score.
    # It answers: "Are new shorts getting an exact 2R entry to the recent low close?"
    red_micro_score = max(0.0, min(100.0, 100.0 - float(micro.get("score", 50.0))))
    fresh_seller_score = (
        0.65 * fresh_seller_entry_proximity
        + 0.25 * red_micro_score
        + 0.10 * min(100.0, (seller_weight / max(avg_volume * 2.0, 1.0)) * 100.0)
    )
    low_seller_weight = float(low_seller_stop.get("weight", 0.0)) if low_seller_stop else 0.0
    low_seller_volume_pressure = min(100.0, (low_seller_weight / max(avg_volume * 2.0, 1.0)) * 100.0)
    low_seller_squeeze_score = (
        0.65 * low_seller_stop_proximity
        + 0.25 * low_seller_volume_pressure
        + 0.10 * float(micro.get("score", 50.0))
    ) if low_seller_stop else 0.0

    return {
        "timeframe": tf, "group": "MAJOR" if tf in MAJOR_TIMEFRAMES else "MINOR",
        "available": True, "current_price": cp, "recent_high_close": None if high_close is None else float(high_close),
        "recent_low_close": None if low_close is None else float(low_close),
        "long_2r_entry": None if long_2r_entry is None else float(long_2r_entry),
        "short_2r_entry": None if short_2r_entry is None else float(short_2r_entry),
        "rr_change_midpoint": None if rr_change_midpoint is None else float(rr_change_midpoint), "rr_state": rr_state,
        "current_long_2r_target": None if current_long_tp is None else float(current_long_tp),
        "current_short_2r_target": None if current_short_tp is None else float(current_short_tp),
        "risk_quality": structure, "seller_tp_band": seller_tp,
        "seller_stop_band": seller_stop, "buyer_tp_band": buyer_tp, "buyer_stop_band": buyer_stop,
        "high_buyer_stop_band": high_buyer_stop,
        "new_seller_2r": new_seller_2r,
        "fresh_seller_score": float(max(0.0, min(100.0, fresh_seller_score))),
        "low_seller_entry_band": low_seller_entry,
        "low_seller_stop_band": low_seller_stop,
        "low_seller_tp_band": low_seller_tp,
        "low_seller_cohorts": len(low_sellers),
        "low_seller_volume_pressure": float(low_seller_volume_pressure),
        "low_seller_stop_proximity": float(low_seller_stop_proximity),
        "low_seller_tp_proximity": float(low_seller_tp_proximity),
        "low_seller_squeeze_score": float(max(0.0, min(100.0, low_seller_squeeze_score))),
        "convergence_center": convergence_center,
        "alignment_score": float(max(0.0, min(100.0, alignment_score))), "tolerance": float(tolerance),
        "incentive": incentive, "micro_confirmation": micro, "cohorts": cohorts[-cohort_bars:],
        "seller_cohorts": len(sellers), "buyer_cohorts": len(buyers),
        "volume_pressure_score": float(recent_volume_pressure), "expected_volume_spike_zone": expected_spike_zone,
        "expected_volume_spike_strength": expected_spike_strength,
    }


def _group_summary(rows: list[dict[str, Any]], group: str) -> dict[str, Any]:
    valid = [r for r in rows if r.get("available") and r.get("group") == group]
    if not valid:
        return {"group": group, "available": False, "score": 0.0, "center": None, "aligned": []}
    weights = np.array([max(float(r.get("alignment_score", 0.0)), 1.0) for r in valid], dtype=float)
    centers = [r.get("convergence_center") for r in valid]
    center_pairs = [(float(c), w) for c, w in zip(centers, weights) if c is not None]
    center = None
    if center_pairs:
        center = float(sum(c * w for c, w in center_pairs) / sum(w for _, w in center_pairs))
    score = float(np.average([float(r["alignment_score"]) for r in valid], weights=weights))
    aligned = [r["timeframe"] for r in valid if float(r["alignment_score"]) >= 70]
    return {"group": group, "available": True, "score": score, "center": center, "aligned": aligned}


def analyze_live_volume_rr(
    ticker: str,
    timeframes: list[str] | None = None,
    current_price: float | None = None,
    cohort_bars: int = 12,
    chart_timeframe: str | None = None,
    include_mtf_frames: bool = False,
) -> dict[str, Any]:
    ticker = str(ticker or "").upper().strip()
    if not ticker:
        raise ValueError("Ticker is required.")
    tfs = [tf for tf in (timeframes or SUPPORTED_TIMEFRAMES) if tf in SUPPORTED_TIMEFRAMES]
    if not tfs:
        raise ValueError("Choose at least one supported timeframe.")
    cohort_bars = max(4, min(30, int(cohort_bars)))

    one_minute = _download_1m(ticker)
    one_hour = _download_1h(ticker) if any(tf in {"1h", "4h"} for tf in tfs) else pd.DataFrame()
    daily = _download_1d(ticker) if "1D" in tfs else pd.DataFrame()

    if one_minute.empty and not any(tf in {"1h", "4h", "1D"} for tf in tfs):
        raise RuntimeError(f"{ticker}: 1-minute market data unavailable.")

    latest_market_price = None
    for source in [one_minute, one_hour, daily]:
        if source is not None and not source.empty:
            latest_market_price = float(source["Close"].iloc[-1])
            break
    cp = float(current_price) if current_price is not None and float(current_price) > 0 else float(latest_market_price or 0.0)
    if cp <= 0:
        raise RuntimeError(f"{ticker}: no usable current price.")

    rows: list[dict[str, Any]] = []
    chart_rows = []
    mtf_frames = {}
    for tf in tfs:
        frame = _frame_for_tf(tf, one_minute, one_hour, daily)
        if include_mtf_frames and frame is not None and not frame.empty:
            # Session-local snapshots only; no additional data request or analysis on the fast refresh.
            mtf_frames[tf] = frame.tail(240).copy()
        if tf == chart_timeframe:
            from chart_research import serialize_bars
            chart_rows = serialize_bars(frame, 120)
        try:
            rows.append(_analyze_timeframe(tf, frame, one_minute, cp, cohort_bars))
        except Exception as exc:
            rows.append({"timeframe": tf, "group": "MAJOR" if tf in MAJOR_TIMEFRAMES else "MINOR", "available": False, "reason": str(exc)})

    major = _group_summary(rows, "MAJOR")
    minor = _group_summary(rows, "MINOR")
    groups = [g for g in [major, minor] if g.get("available")]
    master_score = float(np.mean([g["score"] for g in groups])) if groups else 0.0

    cross_group_distance = None
    cross_group_tolerance = max(abs(cp) * 0.005, 1e-6)
    if major.get("center") is not None and minor.get("center") is not None:
        cross_group_distance = abs(float(major["center"]) - float(minor["center"]))
        cross_bonus = max(0.0, 1.0 - cross_group_distance / cross_group_tolerance) * 15.0
        master_score = min(100.0, master_score + cross_bonus)

    nearing = [r["timeframe"] for r in rows if r.get("available") and float(r.get("alignment_score", 0)) >= 60]
    aligned = [r["timeframe"] for r in rows if r.get("available") and float(r.get("alignment_score", 0)) >= 75]
    new_seller_ready = [
        r["timeframe"] for r in rows
        if r.get("available")
        and (r.get("new_seller_2r") or {}).get("status") == "NEW 2R SELLER ENTRY AVAILABLE"
    ]
    low_seller_stop_near = [
        r["timeframe"] for r in rows
        if r.get("available") and float(r.get("low_seller_squeeze_score", 0)) >= 60
    ]
    major_ready = (not major.get("available")) or major.get("score", 0) >= 70
    minor_ready = (not minor.get("available")) or minor.get("score", 0) >= 68
    if major.get("available") and minor.get("available") and master_score >= 78 and major_ready and minor_ready:
        master_signal = "MAJOR + MINOR 2R INCENTIVES ALIGNING"
    elif master_score >= 78:
        master_signal = "SELECTED 2R TIMEFRAMES ALIGNED"
    elif master_score >= 65:
        master_signal = "2R INCENTIVES NEARING ALIGNMENT"
    else:
        master_signal = "NO BROAD 2R ALIGNMENT"

    # Weighted overall zone from timeframe convergence centers.
    centers = [(float(r["convergence_center"]), max(float(r["alignment_score"]), 1.0)) for r in rows if r.get("available") and r.get("convergence_center") is not None]
    overall_center = None
    if centers:
        overall_center = float(sum(c * w for c, w in centers) / sum(w for _, w in centers))

    gold_volume_confirmation = {"available": False}
    raw_gold = ticker.upper().replace("/", "").replace("_", "")
    if raw_gold == "XAUUSD":
        try:
            gold_volume_confirmation = massive_gc_volume_confirmation(window_minutes=15)
        except Exception as exc:
            gold_volume_confirmation = {"available": False, "reason": str(exc)}

    return {
        "ticker": ticker, "current_price": cp, "timeframes": rows,
        "selected_timeframes": tfs, "major": major, "minor": minor,
        "chart_timeframe": chart_timeframe, "chart_rows": chart_rows,
        **({"mtf_frames": mtf_frames} if include_mtf_frames else {}),
        "master_alignment_score": float(master_score), "master_signal": master_signal,
        "overall_convergence_center": overall_center,
        "timeframes_nearing": nearing, "timeframes_aligned": aligned,
        "new_seller_ready_timeframes": new_seller_ready,
        "low_seller_stop_near_timeframes": low_seller_stop_near,
        "cross_group_distance": cross_group_distance,
        "cohort_bars": cohort_bars,
        "gold_volume_confirmation": gold_volume_confirmation,
        "analyzed_at": datetime.now(NY).isoformat(timespec="seconds"),
        "method_note": (
            "For each red candle, the model estimates a seller entry from matching-color 1m volume inside that candle, uses the nearest prior close high as risk, "
            "and projects an exact 2R buy-to-cover target. For green candles it estimates a buyer entry from 1m green volume, uses the nearest prior close low as risk, "
            "and projects an exact 2R take-profit. The tracker also identifies the exact fresh/new 2R short-entry line to the recent low close and isolates low-entry/late-short cohorts with their own stop and 2R cover bands. Alignment rises when seller 2R cover bands, recent high-buyer stop bands, and the live long 2R entry line converge. "
            "These are inferred incentives, not visible orders. The current price may update from a faster live feed, while 1m remains the finest XAUUSD structural layer used by this tracker. When Massive Futures is configured, XAUUSD also carries a separate COMEX GC centralized traded-volume confirmation layer; GC price is never substituted for XAUUSD. Major-timeframe risk anchors are sanity-checked against ATR and distance caps; invalid remote pivots are remapped or rejected rather than displayed as actionable 2R targets."
        ),
    }


def alert_message(result: dict[str, Any]) -> str:
    major = result.get("major", {})
    minor = result.get("minor", {})
    lines = [
        f"{result.get('ticker')} ${float(result.get('current_price',0)):.4f}",
        f"{result.get('master_signal')} | Alignment {float(result.get('master_alignment_score',0)):.0f}/100",
        f"Overall flip zone: {'—' if result.get('overall_convergence_center') is None else '$'+format(float(result['overall_convergence_center']), '.4f')}",
        f"Major {float(major.get('score',0)):.0f}/100: {', '.join(major.get('aligned',[])) or 'none'}",
        f"Minor {float(minor.get('score',0)):.0f}/100: {', '.join(minor.get('aligned',[])) or 'none'}",
    ]
    top = sorted([r for r in result.get("timeframes",[]) if r.get("available")], key=lambda r: float(r.get("alignment_score",0)), reverse=True)[:4]
    for r in top:
        zone = r.get("convergence_center")
        lines.append(
            f"{r['timeframe']} {float(r.get('alignment_score',0)):.0f}/100 | "
            f"seller TP {('—' if not r.get('seller_tp_band') else '$'+format(float(r['seller_tp_band']['center']), '.4f'))} | "
            f"new short {('$'+format(float((r.get('new_seller_2r') or {}).get('entry_2r')), '.4f')) if (r.get('new_seller_2r') or {}).get('entry_2r') is not None else '—'} | "
            f"low-short stop {('—' if not r.get('low_seller_stop_band') else '$'+format(float(r['low_seller_stop_band']['center']), '.4f'))} | "
            f"high-buyer stop {('—' if not r.get('high_buyer_stop_band') else '$'+format(float(r['high_buyer_stop_band']['center']), '.4f'))} | "
            f"flip {('—' if zone is None else '$'+format(float(zone), '.4f'))}"
        )
    return "\n".join(lines)
