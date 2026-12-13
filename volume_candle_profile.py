from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Any

import numpy as np
import pandas as pd
import market_data as yf

NY = ZoneInfo("America/New_York")

INTERVAL_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60}
STRUCTURE_MAP = {"1m": "15m", "5m": "30m", "15m": "1h", "30m": "4h", "1h": "1D"}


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
    needed = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in out.columns]
    if len(needed) < 5:
        return pd.DataFrame()
    out = out[["Open", "High", "Low", "Close", "Volume"]].copy()
    for c in out.columns:
        out[c] = pd.to_numeric(out[c], errors="coerce")
    return out.dropna(subset=["Open", "High", "Low", "Close"])


def normalize_duration(days: int, hours: int, minutes: int) -> tuple[int, int, int, int]:
    d = max(0, min(30, int(days)))
    h = max(0, min(23, int(hours)))
    m = max(0, min(59, int(minutes)))
    total = d * 1440 + h * 60 + m
    if total <= 0:
        total = 60
        d, h, m = 0, 1, 0
    if total > 30 * 1440:
        total = 30 * 1440
        d, h, m = 30, 0, 0
    return d, h, m, total


def recommend_candle_interval(total_minutes: int) -> str:
    # Keep enough candles to see distribution detail without overloading Yahoo/public hosts.
    if total_minutes <= 180:
        return "1m"
    if total_minutes <= 12 * 60:
        return "5m"
    if total_minutes <= 2 * 1440:
        return "15m"
    if total_minutes <= 7 * 1440:
        return "30m"
    return "1h"


def recommend_structure_timeframe(candle_interval: str, total_minutes: int) -> tuple[str, str]:
    tf = STRUCTURE_MAP.get(candle_interval, "1h")
    rationale = (
        f"{tf} is one structural step above the {candle_interval} volume candles, so support/rejection lines "
        "are less noisy while still being close enough to the selected tracking window."
    )
    if total_minutes >= 14 * 1440:
        tf = "1D"
        rationale = "For a two-to-four-week volume window, Daily structure is less likely to overfit intraday noise."
    return tf, rationale


def _download_volume_window(ticker: str, total_minutes: int, interval: str) -> pd.DataFrame:
    end = datetime.now(NY)
    start = end - timedelta(minutes=total_minutes)
    try:
        df = yf.download(
            ticker,
            start=start,
            end=end + timedelta(minutes=2),
            interval=interval,
            auto_adjust=True,
            progress=False,
            threads=False,
            prepost=True,
        )
    except Exception:
        df = pd.DataFrame()
    out = _flat(df, ticker)
    if out.empty:
        # Fallback periods are intentionally broader, then cut back to the exact wall-clock request.
        fallback_period = "7d" if interval in ("1m", "5m", "15m", "30m") else "1mo"
        try:
            out = _flat(yf.download(
                ticker, period=fallback_period, interval=interval, auto_adjust=True,
                progress=False, threads=False, prepost=True,
            ), ticker)
        except Exception:
            out = pd.DataFrame()
    if out.empty:
        return out
    idx = pd.DatetimeIndex(out.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    out.index = idx.tz_convert(NY)
    cutoff = pd.Timestamp(start)
    if cutoff.tzinfo is None:
        cutoff = cutoff.tz_localize(NY)
    return out[out.index >= cutoff]


def _download_structure(ticker: str, timeframe: str) -> pd.DataFrame:
    if timeframe == "15m":
        period, interval = "1mo", "15m"
    elif timeframe == "30m":
        period, interval = "1mo", "30m"
    elif timeframe in ("1h", "4h"):
        end = datetime.now(NY)
        start = end - timedelta(days=58)
        try:
            base = _flat(yf.download(ticker, start=start, end=end, interval="1h", auto_adjust=True, progress=False, threads=False, prepost=True), ticker)
        except Exception:
            base = pd.DataFrame()
        if timeframe == "1h":
            return base
        if base.empty:
            return base
        idx = pd.DatetimeIndex(base.index)
        if idx.tz is None:
            idx = idx.tz_localize("UTC")
        base.index = idx.tz_convert(NY)
        return base.resample("4h", origin="start_day", offset="4h").agg({
            "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
        }).dropna(subset=["Open", "High", "Low", "Close"])
    else:
        period, interval = "6mo", "1d"
    try:
        return _flat(yf.download(ticker, period=period, interval=interval, auto_adjust=True, progress=False, threads=False, prepost=False), ticker)
    except Exception:
        return pd.DataFrame()


def _allocate_profile(frame: pd.DataFrame, bins: int = 36) -> dict[str, Any]:
    if frame.empty:
        raise RuntimeError("No candles available for the requested tracking window.")
    lo = float(frame["Low"].min())
    hi = float(frame["High"].max())
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        raise RuntimeError("The selected candles do not contain a usable price range.")
    bins = max(12, min(80, int(bins)))
    edges = np.linspace(lo, hi, bins + 1)
    mids = (edges[:-1] + edges[1:]) / 2.0
    green = np.zeros(bins, dtype=float)
    red = np.zeros(bins, dtype=float)

    for _, row in frame.iterrows():
        vol = max(0.0, float(row.get("Volume", 0) or 0))
        if vol <= 0:
            continue
        low = float(row["Low"])
        high = float(row["High"])
        target = green if float(row["Close"]) >= float(row["Open"]) else red
        if high <= low:
            idx = int(np.clip(np.searchsorted(edges, low, side="right") - 1, 0, bins - 1))
            target[idx] += vol
            continue
        span = high - low
        for i in range(bins):
            overlap = max(0.0, min(high, edges[i + 1]) - max(low, edges[i]))
            if overlap > 0:
                target[i] += vol * (overlap / span)

    rows = []
    for i in range(bins):
        rows.append({
            "price_low": float(edges[i]),
            "price_high": float(edges[i + 1]),
            "price_mid": float(mids[i]),
            "green_volume": float(green[i]),
            "red_volume": float(red[i]),
            "total_volume": float(green[i] + red[i]),
        })
    return {"edges": edges, "mids": mids, "green": green, "red": red, "rows": rows}


def _majority_zone(mids: np.ndarray, vols: np.ndarray, edges: np.ndarray, coverage: float = 0.60) -> dict[str, Any]:
    total = float(np.sum(vols))
    if total <= 0:
        return {"total_volume": 0.0, "poc": None, "weighted_average": None, "range_low": None, "range_high": None, "coverage_pct": 0.0}
    poc_i = int(np.argmax(vols))
    selected = {poc_i}
    captured = float(vols[poc_i])
    left, right = poc_i - 1, poc_i + 1
    target = total * float(coverage)
    while captured < target and (left >= 0 or right < len(vols)):
        lv = float(vols[left]) if left >= 0 else -1.0
        rv = float(vols[right]) if right < len(vols) else -1.0
        if rv > lv:
            selected.add(right); captured += max(0.0, rv); right += 1
        else:
            selected.add(left); captured += max(0.0, lv); left -= 1
    lo_i, hi_i = min(selected), max(selected)
    weighted = float(np.sum(mids * vols) / total)
    return {
        "total_volume": total,
        "poc": float(mids[poc_i]),
        "weighted_average": weighted,
        "range_low": float(edges[lo_i]),
        "range_high": float(edges[hi_i + 1]),
        "coverage_pct": float(captured / total * 100.0),
    }


def _dedupe_lines(lines: list[dict[str, Any]], tolerance: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in sorted(lines, key=lambda x: x["timestamp"], reverse=True):
        if any(abs(float(row["level"]) - float(existing["level"])) <= tolerance for existing in out):
            continue
        out.append(row)
    return out


def _structure_lines(frame: pd.DataFrame, timeframe: str) -> dict[str, Any]:
    if frame is None or frame.empty or len(frame) < 5:
        raise RuntimeError(f"Not enough {timeframe} structure bars returned.")
    x = frame.dropna(subset=["Open", "High", "Low", "Close"]).tail(80).copy()
    if len(x) < 5:
        raise RuntimeError(f"Not enough {timeframe} structure bars returned.")

    ranges = (x["High"].astype(float) - x["Low"].astype(float)).clip(lower=0)
    median_range = float(ranges[ranges > 0].median()) if (ranges > 0).any() else 0.0
    px_ref = float(x["Close"].iloc[-1])
    tolerance = max(median_range * 0.20, abs(px_ref) * 0.00075, 1e-6)

    hi_idx = x["High"].astype(float).idxmax()
    lo_idx = x["Low"].astype(float).idxmin()
    hi_row = x.loc[hi_idx]
    lo_row = x.loc[lo_idx]

    major_support = {
        "kind": "MAJOR SUPPORT",
        "level": float(lo_row["Low"]),
        "rejection_close": float(lo_row["Close"]),
        "timestamp": pd.Timestamp(lo_idx).isoformat(),
    }
    major_resistance = {
        "kind": "MAJOR RESISTANCE",
        "level": float(hi_row["High"]),
        "rejection_close": float(hi_row["Close"]),
        "timestamp": pd.Timestamp(hi_idx).isoformat(),
    }

    lows = x["Low"].astype(float).to_numpy()
    highs = x["High"].astype(float).to_numpy()
    minor_supports: list[dict[str, Any]] = []
    minor_resistances: list[dict[str, Any]] = []
    window = 2

    for i in range(window, len(x) - window):
        lo = lows[i]
        hi = highs[i]
        row = x.iloc[i]
        ts = pd.Timestamp(x.index[i]).isoformat()
        if lo <= float(np.min(lows[i-window:i])) and lo <= float(np.min(lows[i+1:i+window+1])):
            minor_supports.append({
                "kind": "MINOR SUPPORT",
                "level": float(lo),
                "rejection_close": float(row["Close"]),
                "timestamp": ts,
            })
        if hi >= float(np.max(highs[i-window:i])) and hi >= float(np.max(highs[i+1:i+window+1])):
            minor_resistances.append({
                "kind": "MINOR RESISTANCE",
                "level": float(hi),
                "rejection_close": float(row["Close"]),
                "timestamp": ts,
            })

    # Include the major extremes in the candidate universe but keep them separately labeled.
    minor_supports = _dedupe_lines(minor_supports, tolerance)
    minor_resistances = _dedupe_lines(minor_resistances, tolerance)

    # Wider-window pivots identify meaningful major swing turnarounds / prior run-up resistance.
    # These are used by the major SHORT 2R logic so an old absolute high cannot create a
    # nonsensical target far below the nearest real support turnaround.
    major_swing_supports: list[dict[str, Any]] = []
    major_swing_resistances: list[dict[str, Any]] = []
    major_window = 4 if len(x) >= 13 else 3
    for i in range(major_window, len(x) - major_window):
        lo = float(lows[i])
        hi = float(highs[i])
        row = x.iloc[i]
        ts = pd.Timestamp(x.index[i]).isoformat()

        left_lows = lows[i-major_window:i]
        right_lows = lows[i+1:i+major_window+1]
        left_highs = highs[i-major_window:i]
        right_highs = highs[i+1:i+major_window+1]

        if lo <= float(np.min(left_lows)) and lo <= float(np.min(right_lows)):
            left_rebound = float(np.max(left_highs)) - lo
            right_rebound = float(np.max(right_highs)) - lo
            prominence = max(0.0, min(left_rebound, right_rebound))
            if prominence >= max(median_range * 0.55, tolerance * 2.0):
                major_swing_supports.append({
                    "kind": "MAJOR SUPPORT TURNAROUND",
                    "level": lo,
                    "rejection_close": float(row["Close"]),
                    "timestamp": ts,
                    "prominence": prominence,
                })

        if hi >= float(np.max(left_highs)) and hi >= float(np.max(right_highs)):
            left_pullback = hi - float(np.min(left_lows))
            right_pullback = hi - float(np.min(right_lows))
            prominence = max(0.0, min(left_pullback, right_pullback))
            if prominence >= max(median_range * 0.55, tolerance * 2.0):
                major_swing_resistances.append({
                    "kind": "PREVIOUS MAJOR RUN-UP RESISTANCE",
                    "level": hi,
                    "rejection_close": float(row["Close"]),
                    "timestamp": ts,
                    "prominence": prominence,
                })

    major_swing_supports = _dedupe_lines(major_swing_supports, tolerance)
    major_swing_resistances = _dedupe_lines(major_swing_resistances, tolerance)

    # Always retain the broad extrema as a last-resort structural candidate, but
    # the short-side selector only uses an extreme if it still produces valid
    # geometry above the nearest major support turnaround.
    if not any(abs(float(z["level"]) - float(major_support["level"])) <= tolerance for z in major_swing_supports):
        major_swing_supports.append({**major_support, "kind": "GLOBAL MAJOR SUPPORT", "prominence": 0.0})
    if not any(abs(float(z["level"]) - float(major_resistance["level"])) <= tolerance for z in major_swing_resistances):
        major_swing_resistances.append({**major_resistance, "kind": "GLOBAL MAJOR RESISTANCE", "prominence": 0.0})

    return {
        "timeframe": timeframe,
        "resistance_high": float(hi_row["High"]),
        "resistance_rejection_close": float(hi_row["Close"]),
        "resistance_timestamp": pd.Timestamp(hi_idx).isoformat(),
        "support_low": float(lo_row["Low"]),
        "support_rejection_close": float(lo_row["Close"]),
        "support_timestamp": pd.Timestamp(lo_idx).isoformat(),
        "major_support": major_support,
        "major_resistance": major_resistance,
        "major_swing_supports": major_swing_supports,
        "major_swing_resistances": major_swing_resistances,
        "minor_supports": minor_supports,
        "minor_resistances": minor_resistances,
        "median_bar_range": median_range,
    }


def _high_volume_nodes(
    mids: np.ndarray,
    vols: np.ndarray,
    edges: np.ndarray,
    color: str,
    max_nodes: int = 3,
) -> list[dict[str, Any]]:
    """Find multiple non-overlapping local high-volume nodes for one candle color."""
    total = float(np.sum(vols))
    if total <= 0 or len(vols) == 0:
        return []

    peak_indexes = []
    for i, v in enumerate(vols):
        left = float(vols[i - 1]) if i > 0 else -1.0
        right = float(vols[i + 1]) if i + 1 < len(vols) else -1.0
        if float(v) > 0 and float(v) >= left and float(v) >= right:
            peak_indexes.append(i)
    peak_indexes.sort(key=lambda i: float(vols[i]), reverse=True)

    used: set[int] = set()
    nodes: list[dict[str, Any]] = []
    for peak_i in peak_indexes:
        if peak_i in used:
            continue
        peak_vol = float(vols[peak_i])
        if peak_vol <= 0:
            continue

        selected = {peak_i}
        threshold = peak_vol * 0.45
        left = peak_i - 1
        while left >= 0 and left not in used and float(vols[left]) >= threshold:
            selected.add(left)
            left -= 1
        right = peak_i + 1
        while right < len(vols) and right not in used and float(vols[right]) >= threshold:
            selected.add(right)
            right += 1

        node_vol = float(sum(float(vols[i]) for i in selected))
        if nodes and node_vol < total * 0.04:
            continue

        used.update(selected)
        lo_i, hi_i = min(selected), max(selected)
        idxs = np.array(sorted(selected), dtype=int)
        weights = vols[idxs].astype(float)
        weighted = float(np.sum(mids[idxs] * weights) / max(float(np.sum(weights)), 1e-12))
        poc_local = int(idxs[int(np.argmax(weights))])

        max_bin = max(float(np.max(vols)), 1e-12)
        local_peak_strength = peak_vol / max_bin * 100.0
        color_share = node_vol / total * 100.0
        node_strength = float(np.clip(0.62 * local_peak_strength + 0.38 * min(100.0, color_share * 2.0), 0.0, 100.0))
        nodes.append({
            "color": color.upper(),
            "rank": 0,
            "range_low": float(edges[lo_i]),
            "range_high": float(edges[hi_i + 1]),
            "poc": float(mids[poc_local]),
            "weighted_average": weighted,
            "node_volume": node_vol,
            "color_volume_pct": color_share,
            "strength": round(node_strength, 1),
            "schema_version": 2,
            "bin_indexes": [int(i) for i in sorted(selected)],
        })
        if len(nodes) >= max_nodes:
            break

    nodes.sort(key=lambda n: float(n["node_volume"]), reverse=True)
    for rank, node in enumerate(nodes, 1):
        node["rank"] = rank
    return nodes


def _nearest_support(lines: list[dict[str, Any]], anchor: float) -> dict[str, Any] | None:
    valid = [x for x in lines if float(x["level"]) < anchor]
    if not valid:
        return None
    return min(valid, key=lambda x: anchor - float(x["level"]))


def _nearest_resistance(lines: list[dict[str, Any]], anchor: float) -> dict[str, Any] | None:
    valid = [x for x in lines if float(x["level"]) > anchor]
    if not valid:
        return None
    return min(valid, key=lambda x: float(x["level"]) - anchor)


def _entry_core(node: dict[str, Any], bin_width: float) -> tuple[float, float]:
    lo = float(node["range_low"])
    hi = float(node["range_high"])
    poc = float(node["poc"])
    avg = float(node["weighted_average"])
    half = max(bin_width * 0.50, (hi - lo) * 0.08)
    core_lo = max(lo, min(poc, avg) - half)
    core_hi = min(hi, max(poc, avg) + half)
    if core_hi <= core_lo:
        core_lo, core_hi = lo, hi
    return float(core_lo), float(core_hi)


def _stop_and_target_band(
    side: str,
    entry_low: float,
    entry_high: float,
    line: dict[str, Any] | None,
    buffer: float,
    target_floor: float | None = None,
) -> dict[str, Any] | None:
    if not line:
        return None

    wick = float(line["level"])
    close = float(line.get("rejection_close", wick))
    side = side.upper()

    if side == "LONG":
        # Likely stop placement spans tight close-line stops through wider wick-break stops.
        stop_high = min(max(wick, close), entry_low - max(buffer * 0.15, 1e-8))
        stop_low = min(wick, close) - buffer
        if stop_high <= stop_low:
            stop_high = min(entry_low - max(buffer * 0.15, 1e-8), wick + buffer * 0.20)
        if stop_high >= entry_low:
            return None
    else:
        stop_low = max(min(wick, close), entry_high + max(buffer * 0.15, 1e-8))
        stop_high = max(wick, close) + buffer
        if stop_high <= stop_low:
            stop_low = max(entry_high + max(buffer * 0.15, 1e-8), wick - buffer * 0.20)
        if stop_low <= entry_high:
            return None

    # 2R target = entry +/- 2*risk = 3*entry - 2*stop.
    vals = [
        3.0 * entry_low - 2.0 * stop_low,
        3.0 * entry_low - 2.0 * stop_high,
        3.0 * entry_high - 2.0 * stop_low,
        3.0 * entry_high - 2.0 * stop_high,
    ]
    raw_target_low, raw_target_high = float(min(vals)), float(max(vals))

    target_low: float | None = raw_target_low
    target_high: float | None = raw_target_high
    valid_2r = True
    structure_limited = False
    constraint = "NONE"
    floor = None

    if side == "SHORT":
        # Price cannot trade below zero. Major-short callers can also provide the
        # closest major support turnaround as a structural floor.
        floor = max(0.0, float(target_floor)) if target_floor is not None else 0.0

        if raw_target_high <= floor + 1e-12:
            # No exact 2R outcome exists before the market reaches the logical floor.
            target_low = None
            target_high = None
            valid_2r = False
            structure_limited = True
            constraint = "SUPPORT ARRIVES BEFORE 2R" if target_floor is not None else "2R WOULD BE NON-POSITIVE"
        else:
            target_low = max(raw_target_low, floor)
            target_high = raw_target_high
            if raw_target_low < floor:
                structure_limited = True
                constraint = "2R BAND CLIPPED AT MAJOR SUPPORT" if target_floor is not None else "2R BAND CLIPPED AT ZERO"

    entry_mid = (float(entry_low) + float(entry_high)) / 2.0
    stop_mid = (float(stop_low) + float(stop_high)) / 2.0
    achievable_rr_to_floor = None
    if side == "SHORT" and target_floor is not None and stop_mid > entry_mid:
        achievable_rr_to_floor = max(0.0, (entry_mid - float(target_floor)) / max(stop_mid - entry_mid, 1e-12))

    return {
        "structure_kind": str(line.get("kind", "")),
        "structure_level": wick,
        "rejection_close": close,
        "structure_timestamp": line.get("timestamp"),
        "stop_range_low": float(stop_low),
        "stop_range_high": float(stop_high),
        "raw_target_2r_range_low": raw_target_low,
        "raw_target_2r_range_high": raw_target_high,
        "target_2r_range_low": target_low,
        "target_2r_range_high": target_high,
        "valid_2r": bool(valid_2r),
        "structure_limited": bool(structure_limited),
        "target_constraint": constraint,
        "target_floor": floor,
        "achievable_rr_to_floor": achievable_rr_to_floor,
    }


def _nearest_major_support_turnaround(structure: dict[str, Any], anchor: float) -> dict[str, Any] | None:
    candidates = [
        z for z in structure.get("major_swing_supports", [])
        if float(z.get("level", 0.0)) < float(anchor)
    ]
    if candidates:
        # "Closest major support turnaround" means the highest significant support below entry.
        return max(candidates, key=lambda z: float(z["level"]))

    fallback = structure.get("major_support")
    if fallback and float(fallback.get("level", 0.0)) < float(anchor):
        return {**fallback, "kind": "GLOBAL MAJOR SUPPORT"}
    return None


def _timestamp_sort_value(value: Any) -> float:
    try:
        return float(pd.Timestamp(value).timestamp())
    except Exception:
        return 0.0


def _select_major_short_plan(
    entry_low: float,
    entry_high: float,
    structure: dict[str, Any],
    buffer: float,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    """Choose a logical prior run-up resistance that keeps a major short 2R above support.

    Returns (plan, chosen_resistance, support_turnaround). A clean plan is preferred.
    If no prior major resistance can produce 2R before the closest major support
    turnaround, the returned plan is structure-limited and exposes no fake 2R TP.
    """
    support = _nearest_major_support_turnaround(structure, entry_low)
    support_level = float(support["level"]) if support else 0.0

    candidates = [
        dict(z) for z in structure.get("major_swing_resistances", [])
        if float(z.get("level", 0.0)) > float(entry_high)
    ]
    broad = structure.get("major_resistance")
    if broad and float(broad.get("level", 0.0)) > float(entry_high):
        if not any(abs(float(z["level"]) - float(broad["level"])) <= max(buffer, 1e-8) for z in candidates):
            candidates.append({**broad, "kind": "GLOBAL MAJOR RESISTANCE", "prominence": 0.0})

    if not candidates:
        return None, None, support

    # Prioritize recent significant run-up resistance; use price distance as tie-breaker.
    candidates.sort(
        key=lambda z: (
            _timestamp_sort_value(z.get("timestamp")),
            -abs(float(z["level"]) - float(entry_high)),
            float(z.get("prominence", 0.0)),
        ),
        reverse=True,
    )

    clean: list[tuple[dict[str, Any], dict[str, Any]]] = []
    limited: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for resistance in candidates:
        plan = _stop_and_target_band(
            "SHORT", entry_low, entry_high, resistance, buffer,
            target_floor=support_level if support else 0.0,
        )
        if not plan:
            continue
        plan["support_turnaround"] = support
        plan["selected_resistance"] = resistance
        raw_low = float(plan.get("raw_target_2r_range_low", float("-inf")))
        raw_high = float(plan.get("raw_target_2r_range_high", float("-inf")))
        # Clean means the entire modeled 2R band stays at/above the closest major support.
        if plan.get("valid_2r") and raw_low >= max(0.0, support_level) - 1e-12:
            plan["selection_reason"] = "Recent major run-up resistance keeps the full 2R target above the closest major support turnaround."
            clean.append((plan, resistance))
        else:
            plan["selection_reason"] = (
                "No clean major 2R before the closest major support turnaround; "
                "support is treated as the structural target limit instead of projecting lower."
            )
            limited.append((plan, resistance))

    if clean:
        plan, resistance = clean[0]
        return plan, resistance, support

    # Do not invent a negative/below-support '2R TP'. Keep the most logical resistance
    # for risk context, but mark the target unavailable if support is reached first.
    if limited:
        plan, resistance = limited[0]
        plan["valid_2r"] = False
        plan["structure_limited"] = True
        plan["target_constraint"] = "NO VALID MAJOR 2R BEFORE SUPPORT"
        plan["target_2r_range_low"] = None
        plan["target_2r_range_high"] = None
        return plan, resistance, support

    return None, None, support


def _context_for_node(
    node: dict[str, Any],
    structure: dict[str, Any],
    median_candle_range: float,
    bin_width: float,
) -> dict[str, Any]:
    anchor = float(node["weighted_average"])
    minor_support = _nearest_support(structure.get("minor_supports", []), anchor)
    minor_resistance = _nearest_resistance(structure.get("minor_resistances", []), anchor)
    major_support = structure.get("major_support")
    major_resistance = structure.get("major_resistance")

    support_line = minor_support or (major_support if major_support and float(major_support["level"]) < anchor else None)
    resistance_line = minor_resistance or (major_resistance if major_resistance and float(major_resistance["level"]) > anchor else None)

    support_distance = anchor - float(support_line["level"]) if support_line else float("inf")
    resistance_distance = float(resistance_line["level"]) - anchor if resistance_line else float("inf")
    near_threshold = max(median_candle_range * 2.0, bin_width * 2.0, abs(anchor) * 0.008)

    if support_distance <= resistance_distance:
        closest_side = "SUPPORT"
        closest_distance = support_distance
    else:
        closest_side = "RESISTANCE"
        closest_distance = resistance_distance

    near = closest_distance <= near_threshold
    context = f"NEAR {closest_side}" if near else f"MID-RANGE · CLOSER TO {closest_side}"

    return {
        "context": context,
        "closest_side": closest_side,
        "near_structure": bool(near),
        "near_threshold": float(near_threshold),
        "minor_support": minor_support,
        "minor_resistance": minor_resistance,
        "major_support": major_support,
        "major_resistance": major_resistance,
        "distance_to_support": None if not np.isfinite(support_distance) else float(support_distance),
        "distance_to_resistance": None if not np.isfinite(resistance_distance) else float(resistance_distance),
    }


def _positioning_for_nodes(
    green_nodes: list[dict[str, Any]],
    red_nodes: list[dict[str, Any]],
    structure: dict[str, Any],
    frame: pd.DataFrame,
    profile_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    if profile_rows:
        bin_width = float(np.median([float(r["price_high"]) - float(r["price_low"]) for r in profile_rows]))
    else:
        bin_width = 0.0
    candle_ranges = (frame["High"].astype(float) - frame["Low"].astype(float)).clip(lower=0)
    median_candle_range = float(candle_ranges[candle_ranges > 0].median()) if (candle_ranges > 0).any() else 0.0
    base_buffer = max(bin_width * 0.35, median_candle_range * 0.12, 1e-6)

    rows: list[dict[str, Any]] = []
    orders: list[dict[str, Any]] = []

    for node in list(green_nodes) + list(red_nodes):
        color = str(node["color"]).upper()
        side = "LONG" if color == "GREEN" else "SHORT"
        entry_low, entry_high = _entry_core(node, bin_width)
        ctx = _context_for_node(node, structure, median_candle_range, bin_width)

        if side == "LONG":
            minor_line = ctx.get("minor_support")
            major_line = ctx.get("major_support")
            opposing_minor = ctx.get("minor_resistance")
            opposing_major = ctx.get("major_resistance")
            if ctx["closest_side"] == "SUPPORT":
                interpretation = "GREEN near support → likely long accumulation / support buyers"
            else:
                interpretation = "GREEN near resistance → likely breakout / late long buyers"
            stop_flow = "SELL stop-loss"
            tp_flow = "SELL take-profit"
        else:
            minor_line = ctx.get("minor_resistance")
            major_line = ctx.get("major_resistance")
            opposing_minor = ctx.get("minor_support")
            opposing_major = ctx.get("major_support")
            if ctx["closest_side"] == "RESISTANCE":
                interpretation = "RED near resistance → likely short/distribution sellers"
            else:
                interpretation = "RED near support → likely breakdown / late short sellers"
            stop_flow = "BUY stop / short squeeze"
            tp_flow = "BUY-to-cover take-profit"

        minor_plan = _stop_and_target_band(side, entry_low, entry_high, minor_line, base_buffer)
        selected_major_resistance = None
        major_support_turnaround = None
        if side == "SHORT":
            major_plan, selected_major_resistance, major_support_turnaround = _select_major_short_plan(
                entry_low, entry_high, structure, base_buffer
            )
            if selected_major_resistance is not None:
                major_line = selected_major_resistance
            if major_support_turnaround is not None:
                opposing_major = major_support_turnaround
        else:
            major_plan = _stop_and_target_band(side, entry_low, entry_high, major_line, base_buffer)

        row = {
            **{k: v for k, v in node.items() if k != "bin_indexes"},
            "side": side,
            "entry_range_low": entry_low,
            "entry_range_high": entry_high,
            "context": ctx["context"],
            "closest_side": ctx["closest_side"],
            "near_structure": ctx["near_structure"],
            "interpretation": interpretation,
            "distance_to_support": ctx.get("distance_to_support"),
            "distance_to_resistance": ctx.get("distance_to_resistance"),
            "minor_plan": minor_plan,
            "major_plan": major_plan,
            "opposing_minor": opposing_minor,
            "opposing_major": opposing_major,
            "selected_major_resistance": selected_major_resistance,
            "major_support_turnaround": major_support_turnaround,
        }
        rows.append(row)

        # Stack pressure uses both total color-volume share and how sharply that volume
        # concentrates around the local node/POC.
        weight = 0.65 * float(node.get("color_volume_pct", 0.0)) + 0.35 * float(node.get("strength", node.get("color_volume_pct", 0.0)))
        for scope, plan in (("MINOR", minor_plan), ("MAJOR", major_plan)):
            if not plan:
                continue
            orders.append({
                "order_type": "STOP",
                "flow": stop_flow,
                "side": side,
                "color": color,
                "scope": scope,
                "range_low": float(plan["stop_range_low"]),
                "range_high": float(plan["stop_range_high"]),
                "weight": weight * (1.0 if scope == "MINOR" else 0.75),
                "source": f"{color} node #{node['rank']} {scope.lower()} structure",
            })
            if (
                plan.get("valid_2r", True)
                and plan.get("target_2r_range_low") is not None
                and plan.get("target_2r_range_high") is not None
            ):
                orders.append({
                    "order_type": "TAKE PROFIT",
                    "flow": tp_flow,
                    "side": side,
                    "color": color,
                    "scope": scope,
                    "range_low": float(plan["target_2r_range_low"]),
                    "range_high": float(plan["target_2r_range_high"]),
                    "weight": weight * (1.0 if scope == "MINOR" else 0.75),
                    "source": f"{color} node #{node['rank']} {scope.lower()} 2R",
                })

    # Merge overlapping inferred order bands so stacked automatic exits become visible.
    clusters: list[dict[str, Any]] = []
    for flow_group in ("SELL", "BUY"):
        candidates = [
            o for o in orders
            if (flow_group == "SELL" and o["flow"].startswith("SELL"))
            or (flow_group == "BUY" and o["flow"].startswith("BUY"))
        ]
        candidates.sort(key=lambda o: float(o["range_low"]))
        merged: list[dict[str, Any]] = []
        for o in candidates:
            lo, hi = float(o["range_low"]), float(o["range_high"])
            if not merged or lo > float(merged[-1]["range_high"]) + max(bin_width, 1e-6):
                merged.append({
                    "flow_group": flow_group,
                    "range_low": lo,
                    "range_high": hi,
                    "weight": float(o["weight"]),
                    "stack_count": 1,
                    "sources": [o["source"]],
                    "order_types": [o["order_type"]],
                })
            else:
                m = merged[-1]
                m["range_high"] = max(float(m["range_high"]), hi)
                m["weight"] = float(m["weight"]) + float(o["weight"])
                m["stack_count"] = int(m["stack_count"]) + 1
                m["sources"].append(o["source"])
                if o["order_type"] not in m["order_types"]:
                    m["order_types"].append(o["order_type"])
        clusters.extend(merged)

    clusters.sort(key=lambda c: (float(c["weight"]), int(c["stack_count"])), reverse=True)
    return {
        "nodes": rows,
        "order_bands": orders,
        "stacked_order_clusters": clusters,
        "bin_width": float(bin_width),
        "median_candle_range": float(median_candle_range),
        "note": (
            "These are inferred 2R positioning bands, not visible broker orders. Green/red candle color cannot identify trader identity. "
            "The model treats high green-volume nodes as likely long-buyer positioning and high red-volume nodes as likely short/seller positioning, "
            "then estimates tight-to-wide stops from rejection-close through wick structure and projects 2R take-profit bands. "
            "For major SHORT positioning, the stop is selected from a prior major run-up resistance and the 2R target is only shown when it remains at or above the closest major support turnaround; otherwise the plan is marked structure-limited rather than projecting a negative or below-support target."
        ),
    }

def _rr_map(structure: dict[str, Any], green_zone: dict[str, Any], red_zone: dict[str, Any], current_price: float = 0.0) -> dict[str, Any]:
    support_stop = float(structure["support_low"])
    long_target = float(structure["resistance_rejection_close"])
    short_stop = float(structure["resistance_high"])
    short_target = float(structure["support_rejection_close"])

    long_threshold = (long_target + 2.0 * support_stop) / 3.0 if long_target > support_stop else 0.0
    short_threshold = (2.0 * short_stop + short_target) / 3.0 if short_stop > short_target else 0.0

    def overlap(a0, a1, b0, b1):
        lo, hi = max(a0, b0), min(a1, b1)
        return (lo, hi) if hi >= lo else None

    long_volume_zone = None
    if green_zone.get("range_low") is not None and long_threshold > support_stop:
        long_volume_zone = overlap(float(green_zone["range_low"]), float(green_zone["range_high"]), support_stop, long_threshold)
    short_volume_zone = None
    if red_zone.get("range_low") is not None and short_stop > short_threshold:
        short_volume_zone = overlap(float(red_zone["range_low"]), float(red_zone["range_high"]), short_threshold, short_stop)

    status = "WAIT / MIDDLE"
    if current_price > 0:
        if support_stop < current_price <= long_threshold:
            status = "LONG 2R GEOMETRY AVAILABLE"
        elif short_threshold <= current_price < short_stop:
            status = "SHORT 2R GEOMETRY AVAILABLE"
        elif current_price <= support_stop or current_price >= short_stop:
            status = "OUTSIDE CURRENT STRUCTURE — REMAP LEVELS"

    return {
        "long": {
            "stop": support_stop,
            "target": long_target,
            "max_entry_for_2r": long_threshold,
            "qualifying_zone_low": support_stop,
            "qualifying_zone_high": long_threshold,
            "volume_aligned_zone": list(long_volume_zone) if long_volume_zone else None,
        },
        "short": {
            "stop": short_stop,
            "target": short_target,
            "min_entry_for_2r": short_threshold,
            "qualifying_zone_low": short_threshold,
            "qualifying_zone_high": short_stop,
            "volume_aligned_zone": list(short_volume_zone) if short_volume_zone else None,
        },
        "current_status": status,
    }


def analyze_frame(
    frame: pd.DataFrame,
    candle_interval: str,
    total_minutes: int,
    structure_frame: pd.DataFrame,
    structure_timeframe: str,
    current_price: float = 0.0,
    bins: int = 36,
) -> dict[str, Any]:
    profile = _allocate_profile(frame, bins=bins)
    green = _majority_zone(profile["mids"], profile["green"], profile["edges"])
    red = _majority_zone(profile["mids"], profile["red"], profile["edges"])
    structure = _structure_lines(structure_frame, structure_timeframe)
    rr = _rr_map(structure, green, red, current_price=current_price)
    green_nodes = _high_volume_nodes(profile["mids"], profile["green"], profile["edges"], "GREEN")
    red_nodes = _high_volume_nodes(profile["mids"], profile["red"], profile["edges"], "RED")
    positioning = _positioning_for_nodes(green_nodes, red_nodes, structure, frame, profile["rows"])

    green_total = float(frame.loc[frame["Close"] >= frame["Open"], "Volume"].fillna(0).sum())
    red_total = float(frame.loc[frame["Close"] < frame["Open"], "Volume"].fillna(0).sum())
    total = green_total + red_total
    dominant = "GREEN" if green_total > red_total else "RED" if red_total > green_total else "BALANCED"
    green_pct = green_total / total * 100.0 if total > 0 else 0.0
    red_pct = red_total / total * 100.0 if total > 0 else 0.0

    return {
        "candle_interval": candle_interval,
        "tracking_minutes": int(total_minutes),
        "bars": int(len(frame)),
        "green_candles": int((frame["Close"] >= frame["Open"]).sum()),
        "red_candles": int((frame["Close"] < frame["Open"]).sum()),
        "green_total_volume": green_total,
        "red_total_volume": red_total,
        "green_volume_pct": green_pct,
        "red_volume_pct": red_pct,
        "dominant_color": dominant,
        "green_profile": green,
        "red_profile": red,
        "profile_rows": profile["rows"],
        "structure": structure,
        "rr2": rr,
        "green_high_volume_nodes": green_nodes,
        "red_high_volume_nodes": red_nodes,
        "positioning_2r": positioning,
    }


def analyze_volume_candles(
    ticker: str,
    days: int = 0,
    hours: int = 4,
    minutes: int = 0,
    candle_interval: str = "Auto",
    current_price: float = 0.0,
    bins: int = 36,
) -> dict[str, Any]:
    ticker = str(ticker or "").upper().strip()
    if not ticker:
        raise ValueError("Ticker is required.")
    d, h, m, total_minutes = normalize_duration(days, hours, minutes)
    recommended = recommend_candle_interval(total_minutes)
    interval = recommended if str(candle_interval) == "Auto" else str(candle_interval)
    if interval not in INTERVAL_MINUTES:
        raise ValueError(f"Unsupported candle interval: {interval}")

    frame = _download_volume_window(ticker, total_minutes, interval)
    if frame.empty:
        raise RuntimeError(f"{ticker}: no candle data returned for the selected duration.")
    structure_tf, structure_reason = recommend_structure_timeframe(interval, total_minutes)
    structure_frame = _download_structure(ticker, structure_tf)
    result = analyze_frame(
        frame, interval, total_minutes, structure_frame, structure_tf,
        current_price=float(current_price or 0.0), bins=bins,
    )
    result.update({
        "ticker": ticker,
        "requested_days": d,
        "requested_hours": h,
        "requested_minutes": m,
        "recommended_candle_interval": recommended,
        "recommended_structure_timeframe": structure_tf,
        "structure_timeframe_reason": structure_reason,
        "current_price": float(current_price or 0.0),
        "analyzed_at": datetime.now(NY).isoformat(timespec="seconds"),
        "method_note": (
            "Each candle's volume is distributed across every price bin touched by its high-low range in proportion to overlap, "
            "then green and red candles are profiled separately. The majority range expands contiguously from that color's highest-volume price bin until at least 60% of that color's volume is captured."
        ),
    })
    return result
