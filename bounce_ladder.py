from __future__ import annotations

from math import ceil, log
from typing import Any

import numpy as np
import pandas as pd


def _f(v: float | int) -> float:
    return float(v)


def _model_for_rr(
    low: float,
    high: float,
    start: float,
    rr: float,
    exhaustion_pct: float = 1.0,
    first_direction: str = "AUTO",
) -> dict[str, Any]:
    width = high - low
    midpoint = (high + low) / 2.0
    q = 1.0 / (1.0 + rr)

    # Exact threshold where reward to the far boundary equals rr times risk
    # to the opposite boundary.
    long_entry_max = low + width * q
    short_entry_min = high - width * q

    long_rr_at_start = None
    short_rr_at_start = None
    if start > low:
        long_rr_at_start = (high - start) / (start - low)
    if start < high:
        short_rr_at_start = (start - low) / (high - start)

    if long_rr_at_start is not None and long_rr_at_start >= rr:
        start_status = "LONG QUALIFIES"
    elif short_rr_at_start is not None and short_rr_at_start >= rr:
        start_status = "SHORT QUALIFIES"
    else:
        start_status = "WAIT / MIDDLE"

    direction = str(first_direction or "AUTO").upper()
    if direction.startswith("AFTER BIG RISE") or direction in ("DOWN", "SHORT"):
        first = "DOWN"
    elif direction.startswith("AFTER BIG FALL") or direction in ("UP", "LONG"):
        first = "UP"
    else:
        first = "DOWN" if start >= midpoint else "UP"

    exhaustion_width = width * max(0.0001, exhaustion_pct / 100.0)

    # Theoretical nested contraction model. A stop-to-target span contains
    # 1R of risk + rr R of reward. After a completed two-sided cycle, the
    # simulator assumes the unresolved active range is the remaining 1R share.
    # This is a heuristic for visualizing exhaustion, not a market law.
    cycles = 0
    active_width = width
    while active_width > exhaustion_width and cycles < 50:
        active_width *= q
        cycles += 1

    path: list[dict[str, Any]] = [
        {
            "step": 0,
            "price": start,
            "label": "Starting point",
            "cycle": 0,
            "direction": "START",
            "lower_envelope": low,
            "upper_envelope": high,
            "anchor": start,
        }
    ]
    envelopes: list[dict[str, Any]] = []
    lo = low
    hi = high
    step = 0

    for cycle in range(1, cycles + 1):
        envelopes.append({
            "cycle": cycle,
            "low": lo,
            "high": hi,
            "width": hi - lo,
            "width_pct_original": (hi - lo) / width * 100.0,
        })
        order = [("DOWN", lo), ("UP", hi)] if first == "DOWN" else [("UP", hi), ("DOWN", lo)]
        for leg_dir, target in order:
            step += 1
            path.append({
                "step": step,
                "price": target,
                "label": f"Cycle {cycle} {leg_dir.lower()} target",
                "cycle": cycle,
                "direction": leg_dir,
                "lower_envelope": lo,
                "upper_envelope": hi,
                "anchor": start,
            })

        # Contract asymmetrically toward the user-selected anchor, preserving
        # how far the anchor sits from each side of the original range.
        lo = start - (start - lo) * q
        hi = start + (hi - start) * q

    final_width = max(0.0, hi - lo)
    envelopes.append({
        "cycle": cycles + 1,
        "low": lo,
        "high": hi,
        "width": final_width,
        "width_pct_original": final_width / width * 100.0,
    })

    # Distance from starting point to actionable zones.
    if start > long_entry_max:
        distance_to_long = start - long_entry_max
    else:
        distance_to_long = 0.0
    if start < short_entry_min:
        distance_to_short = short_entry_min - start
    else:
        distance_to_short = 0.0

    # A segment that goes from one outer side to the other necessarily crosses
    # the anchor on the second leg. This is useful as a simple "back to start"
    # reference while the nested cycles show later exhaustion.
    return_leg = 2 if cycles >= 1 else 0

    return {
        "rr": rr,
        "risk_fraction": q,
        "long_entry_range_low": low,
        "long_entry_range_high": long_entry_max,
        "short_entry_range_low": short_entry_min,
        "short_entry_range_high": high,
        "neutral_range_low": long_entry_max,
        "neutral_range_high": short_entry_min,
        "long_entry_threshold": long_entry_max,
        "short_entry_threshold": short_entry_min,
        "long_stop": low,
        "long_target": high,
        "short_stop": high,
        "short_target": low,
        "long_rr_at_start": long_rr_at_start,
        "short_rr_at_start": short_rr_at_start,
        "start_status": start_status,
        "distance_to_long_zone": distance_to_long,
        "distance_to_short_zone": distance_to_short,
        "first_direction": first,
        "contraction_factor": q,
        "exhaustion_pct_original": exhaustion_pct,
        "exhaustion_width": exhaustion_width,
        "theoretical_cycles": cycles,
        "theoretical_bounces": cycles * 2,
        "first_return_crossing_leg": return_leg,
        "final_active_low": lo,
        "final_active_high": hi,
        "final_active_width": final_width,
        "path": path,
        "envelopes": envelopes,
        "method_note": (
            f"Theoretical nested {rr:g}R contraction: after each completed long+short cycle, "
            f"the active range contracts by 1/(1+R) = {q:.3f} toward the selected starting point. "
            f"Exhaustion is modeled when the active range is <= {exhaustion_pct:g}% of the original range."
        ),
    }


def analyze_bounce_ladder(
    low: float,
    high: float,
    start: float,
    first_direction: str = "AUTO",
    exhaustion_pct: float = 1.0,
) -> dict[str, Any]:
    try:
        low = _f(low)
        high = _f(high)
        start = _f(start)
        exhaustion_pct = _f(exhaustion_pct)
    except Exception:
        return {"available": False, "reason": "High, low and starting point must be numeric."}

    if high <= low:
        return {"available": False, "reason": "High must be greater than low."}
    if start < low or start > high:
        return {"available": False, "reason": "Starting point must be inside the selected high/low range."}
    if exhaustion_pct <= 0 or exhaustion_pct >= 25:
        return {"available": False, "reason": "Exhaustion threshold must be greater than 0% and below 25%."}

    width = high - low
    midpoint = (high + low) / 2.0
    rr15 = _model_for_rr(low, high, start, 1.5, exhaustion_pct, first_direction)
    rr20 = _model_for_rr(low, high, start, 2.0, exhaustion_pct, first_direction)

    return {
        "available": True,
        "low": low,
        "high": high,
        "start": start,
        "range_width": width,
        "midpoint": midpoint,
        "start_location_pct": (start - low) / width * 100.0,
        "rr_1_5": rr15,
        "rr_2_0": rr20,
        "summary": {
            "rr_1_5_long_max": rr15["long_entry_threshold"],
            "rr_1_5_short_min": rr15["short_entry_threshold"],
            "rr_1_5_bounces": rr15["theoretical_bounces"],
            "rr_2_0_long_max": rr20["long_entry_threshold"],
            "rr_2_0_short_min": rr20["short_entry_threshold"],
            "rr_2_0_bounces": rr20["theoretical_bounces"],
        },
        "limitations": [
            "Real markets do not have a guaranteed or automatic bounce count; new liquidity, news, volatility and gaps can reset the range.",
            "The long/short entry thresholds assume the opposite range boundary is the stop and the far boundary is the profit target.",
            "The exhaustion count is a deterministic contraction simulation, not a forecast of how many real reversals must occur.",
            "A break outside the selected high/low range invalidates the current ladder and the range should be redefined.",
        ],
    }



def _cascade_path_mode_from_profile(profile: dict[str, Any]) -> str:
    raw = str(profile.get("path_mode", profile.get("path_mode_label", "AUTO")) or "AUTO").strip().upper()
    if raw in ("DOWN", "START DOWN") or "DOWN" in raw:
        return "DOWN"
    if raw in ("UP", "START UP") or "UP" in raw:
        return "UP"
    return "AUTO"


def _cascade_stage_specs_from_profile(profile: dict[str, Any]) -> list[dict[str, Any]]:
    specs = profile.get("stage_specs")
    if specs is None:
        # Browser/mobile preset shape. Kept here so imported/exported presets can
        # be reused without hand-editing their schema.
        specs = profile.get("stageSpecs", [])
    out: list[dict[str, Any]] = []
    for row in specs or []:
        side = str(row.get("side", "SHORT") or "SHORT").upper()
        if side not in ("LONG", "SHORT"):
            continue
        values = row.get("risk_values")
        if values is None:
            values = row.get("riskValues")
        if values is None:
            raw = str(row.get("riskText", "") or "")
            values = []
            for part in raw.replace("$", "").replace("%", "").split(","):
                try:
                    values.append(float(part.strip()))
                except Exception:
                    pass
        clean: list[float] = []
        for value in values or []:
            try:
                value = float(value)
            except Exception:
                continue
            if value > 0 and value not in clean:
                clean.append(value)
        if not clean:
            continue
        mode = str(row.get("risk_mode", row.get("riskMode", "ABSOLUTE")) or "ABSOLUTE").upper()
        out.append({"side": side, "risk_values": clean, "risk_mode": "PERCENT" if mode == "PERCENT" else "ABSOLUTE"})
    return out


def analyze_bounce_cascade_profile(
    low: float,
    high: float,
    start: float,
    profile: dict[str, Any],
    profile_name: str = "",
    stage_specs_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run Bounce Ladder through the exact Volume Pressure cascade engine.

    The selected range remains a visual/invalidating boundary. Cascade entries,
    stops, exact 2R targets, conversion weights, reversals and path decisions are
    produced by ``simulate_stack_conversion_cascade`` so Bounce Ladder and Volume
    Pressure cannot silently drift into two different cascade implementations.
    """
    try:
        low = _f(low); high = _f(high); start = _f(start)
    except Exception:
        return {"available": False, "reason": "High, low and starting point must be numeric."}
    if high <= low:
        return {"available": False, "reason": "High must be greater than low."}
    if start < low or start > high:
        return {"available": False, "reason": "Starting point must be inside the selected high/low range."}
    if not isinstance(profile, dict) or not profile:
        return {"available": False, "reason": "Choose a saved Volume Pressure cascade profile."}

    specs = stage_specs_override or _cascade_stage_specs_from_profile(profile)
    if not specs:
        return {"available": False, "reason": "The selected cascade profile has no usable stage risk values."}

    # Imported lazily to keep the original range-only Bounce Ladder usable in
    # minimal environments and to avoid duplicating any cascade math here.
    from volume_positioning import simulate_stack_conversion_cascade

    path_mode = _cascade_path_mode_from_profile(profile)
    try:
        merge_tolerance = float(profile.get("merge_tolerance", profile.get("tolerance", max(0.01, start * 0.0001))) or 0.01)
        reversal_pct = float(profile.get("reversal_pct", profile.get("reversalThreshold", 60.0)) or 60.0)
    except Exception:
        merge_tolerance, reversal_pct = max(0.01, start * 0.0001), 60.0
    reversal_threshold = min(0.95, max(0.05, reversal_pct / 100.0))

    try:
        cascade = simulate_stack_conversion_cascade(
            anchor_price=start,
            anchor_kind="BOUNCE LADDER · SAVED VOLUME PRESSURE CASCADE",
            stages=specs,
            merge_tolerance=merge_tolerance,
            rr_multiple=2.0,
            path_mode=path_mode,
            reversal_threshold=reversal_threshold,
            continuation_reserve_factor=float(profile.get("continuation_reserve_factor", float(profile.get("continuation_reserve_pct",35.0))/100.0) or 0.35),
            min_reversal_cluster_share=float(profile.get("min_reversal_cluster_share", float(profile.get("min_reversal_cluster_pct",10.0))/100.0) or 0.10),
            sequential_confirmation=bool(profile.get("sequential_confirmation", True)),
        )
    except Exception as exc:
        return {"available": False, "reason": f"Cascade profile failed: {type(exc).__name__}: {exc}"}

    path = [{"step": 0, "stage": 0, "price": start, "label": "Anchor", "inside_range": True}]
    first_breach = None
    for stage in cascade.get("stages", []) or []:
        price = stage.get("dominant_price")
        try:
            price = float(price)
        except Exception:
            continue
        inside = low <= price <= high
        row = {
            "step": int(stage.get("stage", len(path))),
            "stage": int(stage.get("stage", len(path))),
            "price": price,
            "label": f"Stage {stage.get('stage')} most-stack",
            "inside_range": inside,
            "path_direction": stage.get("path_direction"),
            "next_direction": stage.get("next_direction"),
            "reversal": bool(stage.get("reversal", False)),
        }
        path.append(row)
        if not inside and first_breach is None:
            first_breach = dict(row)

    candles = []
    for candle in cascade.get("simulated_candles", []) or []:
        row = dict(candle)
        try:
            row["range_breach_low"] = float(row.get("low")) < low
            row["range_breach_high"] = float(row.get("high")) > high
        except Exception:
            row["range_breach_low"] = row["range_breach_high"] = False
        candles.append(row)

    return {
        "available": True,
        "profile_name": str(profile_name or "Saved cascade profile"),
        "low": low,
        "high": high,
        "start": start,
        "path_mode": path_mode,
        "merge_tolerance": merge_tolerance,
        "reversal_threshold_pct": reversal_threshold * 100.0,
        "continuation_reserve_pct": 100.0*float(cascade.get("continuation_reserve_factor",0.35)),
        "min_reversal_cluster_pct": 100.0*float(cascade.get("min_reversal_cluster_share",0.10)),
        "sequential_confirmation": bool(cascade.get("sequential_confirmation",True)),
        "autofill_mode": str(profile.get("autofill_mode", profile.get("autoMode", "Manual")) or "Manual"),
        "stage_specs": specs,
        "stage_count": len(specs),
        "cascade": cascade,
        "path": path,
        "first_range_breach": first_breach,
        "simulated_candles": candles,
        "method_note": "Uses the same stop/2R conversion, weighting, path and reversal engine as Volume Pressure. The Bounce Ladder high/low are range boundaries; a modeled move beyond either boundary invalidates that selected range.",
    }


# -----------------------------------------------------------------------------
# V60 market-aware Bounce Ladder
# -----------------------------------------------------------------------------

BOUNCE_STACK_PRESETS: dict[str, dict[str, Any]] = {
    "Balanced · Volume + Incentive": {
        "lookback_minutes": 360,
        "stage_count": 10,
        "volume_power": 1.75,
        "recency_half_life_minutes": 120.0,
        "major_weight_quantile": 0.65,
        "conversion_weight": 1.00,
        "tp_weight": 0.82,
        "merge_atr_fraction": 0.08,
        "continuation_reserve": 0.35,
        "reversal_threshold": 0.60,
        "min_major_stacks": 3,
        "use_xau_5s": True,
        "description": "Balanced range cascade. Volume is emphasized, then recency and side incentive choose the risk tier.",
    },
    "Micro · Fast Stop Chain": {
        "lookback_minutes": 180,
        "stage_count": 12,
        "volume_power": 1.65,
        "recency_half_life_minutes": 55.0,
        "major_weight_quantile": 0.58,
        "conversion_weight": 1.00,
        "tp_weight": 0.86,
        "merge_atr_fraction": 0.055,
        "continuation_reserve": 0.28,
        "reversal_threshold": 0.56,
        "min_major_stacks": 4,
        "use_xau_5s": True,
        "description": "More steps and tighter clustering for 1m/5m intraday stop chains.",
    },
    "Heavy Volume · Major Stacks": {
        "lookback_minutes": 480,
        "stage_count": 9,
        "volume_power": 2.15,
        "recency_half_life_minutes": 150.0,
        "major_weight_quantile": 0.72,
        "conversion_weight": 1.08,
        "tp_weight": 0.78,
        "merge_atr_fraction": 0.10,
        "continuation_reserve": 0.42,
        "reversal_threshold": 0.64,
        "min_major_stacks": 3,
        "use_xau_5s": True,
        "description": "Strongly favors the highest-volume stop clusters and makes small counter-flow less likely to reverse the path.",
    },
    "Fall-Off · Long Stop Hunt": {
        "lookback_minutes": 360,
        "stage_count": 12,
        "volume_power": 1.95,
        "recency_half_life_minutes": 105.0,
        "major_weight_quantile": 0.62,
        "conversion_weight": 1.10,
        "tp_weight": 0.88,
        "merge_atr_fraction": 0.075,
        "continuation_reserve": 0.38,
        "reversal_threshold": 0.58,
        "min_major_stacks": 3,
        "use_xau_5s": True,
        "downside_incentive_boost": 0.10,
        "description": "Downside stress preset. Long-stop SELL conversions receive extra weight while the model walks toward the range low.",
    },
    "Squeeze · Short Stop Hunt": {
        "lookback_minutes": 360,
        "stage_count": 12,
        "volume_power": 1.95,
        "recency_half_life_minutes": 105.0,
        "major_weight_quantile": 0.62,
        "conversion_weight": 1.10,
        "tp_weight": 0.84,
        "merge_atr_fraction": 0.075,
        "continuation_reserve": 0.38,
        "reversal_threshold": 0.58,
        "min_major_stacks": 3,
        "use_xau_5s": True,
        "upside_incentive_boost": 0.10,
        "description": "Upside stress preset. Short-stop BUY conversions receive extra weight while the model walks toward the range high.",
    },
    "Wide · 15m / 30m Structure": {
        "lookback_minutes": 1440,
        "stage_count": 8,
        "volume_power": 1.85,
        "recency_half_life_minutes": 300.0,
        "major_weight_quantile": 0.70,
        "conversion_weight": 1.00,
        "tp_weight": 0.78,
        "merge_atr_fraction": 0.12,
        "continuation_reserve": 0.45,
        "reversal_threshold": 0.65,
        "min_major_stacks": 3,
        "use_xau_5s": False,
        "description": "Wider clustering and slower decay for 15m/30m structure while still using 1m opens as the stack-entry guide.",
    },
}


def bounce_stack_preset(name: str | None = None) -> dict[str, Any]:
    key = str(name or "Balanced · Volume + Incentive")
    base = BOUNCE_STACK_PRESETS.get(key) or BOUNCE_STACK_PRESETS["Balanced · Volume + Incentive"]
    return dict(base)


def _flat_market_frame(df: pd.DataFrame | None, ticker: str = "") -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    x = df.copy()
    if isinstance(x.columns, pd.MultiIndex):
        try:
            if ticker and ticker in x.columns.get_level_values(0):
                x = x[ticker].copy()
            elif ticker and ticker in x.columns.get_level_values(-1):
                x = x.xs(ticker, axis=1, level=-1).copy()
            else:
                x.columns = x.columns.get_level_values(0)
        except Exception:
            x.columns = [c[0] if isinstance(c, tuple) else c for c in x.columns]
    rename = {str(c).lower(): c for c in x.columns}
    cmap = {}
    for canon in ("Open", "High", "Low", "Close", "Volume"):
        src = rename.get(canon.lower())
        if src is not None:
            cmap[src] = canon
    x = x.rename(columns=cmap)
    cols = [c for c in ("Open", "High", "Low", "Close", "Volume") if c in x.columns]
    if not all(c in cols for c in ("Open", "High", "Low", "Close")):
        return pd.DataFrame()
    x = x[cols].copy()
    if "Volume" not in x.columns:
        x["Volume"] = 1.0
    for c in ("Open", "High", "Low", "Close", "Volume"):
        x[c] = pd.to_numeric(x[c], errors="coerce")
    x = x.dropna(subset=["Open", "High", "Low", "Close"])
    x["Volume"] = x["Volume"].fillna(0.0).clip(lower=0.0)
    return x.sort_index()


def _resample_market_frame(one: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    tf = str(timeframe or "5m").lower()
    rule = {"1m": "1min", "5m": "5min", "15m": "15min", "30m": "30min"}.get(tf, "5min")
    if tf == "1m":
        return one.copy()
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    return one.resample(rule, origin="start_day").agg(agg).dropna(subset=["Open", "High", "Low", "Close"])


def _atr_value(frame: pd.DataFrame, length: int = 14) -> float:
    if frame is None or frame.empty:
        return 0.0
    h = frame["High"].astype(float)
    l = frame["Low"].astype(float)
    c = frame["Close"].astype(float)
    pc = c.shift(1)
    tr = pd.concat([(h-l).abs(), (h-pc).abs(), (l-pc).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/max(2, int(length)), adjust=False).mean()
    try:
        return max(float(atr.iloc[-1]), 0.0)
    except Exception:
        return 0.0


def _profile_absolute_ladder(profile: dict[str, Any] | None, anchor: float) -> list[float]:
    rows = _cascade_stage_specs_from_profile(profile or {}) if profile else []
    values: list[float] = []
    for row in rows:
        mode = str(row.get("risk_mode", "ABSOLUTE")).upper()
        for v in row.get("risk_values", []) or []:
            try:
                r = float(v)
            except Exception:
                continue
            if r <= 0:
                continue
            if mode == "PERCENT":
                r = anchor * r / 100.0
            if r > 0:
                values.append(r)
    return sorted(set(round(v, 8) for v in values if v > 0))


def _auto_side_context(auto: dict[str, Any], side: str, fallback_ladder: list[float]) -> dict[str, Any]:
    side = str(side).upper()
    rows = [x for x in (auto.get("stage_specs", []) or []) if str(x.get("side", "")).upper() == side]
    risks: list[float] = []
    incentives: list[float] = []
    for row in rows:
        for r in row.get("risk_values", []) or []:
            try:
                if float(r) > 0:
                    risks.append(float(r))
            except Exception:
                pass
        try:
            incentives.append(float(row.get("side_incentive_score", 50.0)) / 100.0)
        except Exception:
            pass
    if not risks:
        risks = list(fallback_ladder)
    risks = sorted(set(float(x) for x in risks if float(x) > 0))
    if not risks:
        risks = [0.01]
    incentive = float(np.clip(np.mean(incentives) if incentives else 0.5, 0.0, 1.0))
    return {"side": side, "risk_values": risks, "incentive": incentive}


def _choose_incentive_risk(ctx: dict[str, Any], local_incentive: float) -> float:
    values = sorted(float(x) for x in (ctx.get("risk_values") or []) if float(x) > 0)
    if not values:
        return 0.01
    pct = float(np.clip(0.72 * float(ctx.get("incentive", 0.5)) + 0.28 * float(local_incentive), 0.0, 1.0))
    idx = int(round(pct * (len(values) - 1)))
    return float(values[max(0, min(len(values)-1, idx))])


def _candidate_weight(row: pd.Series, latest_time: Any, vol_median: float, preset: dict[str, Any], side_incentive: float) -> float:
    volume = max(float(row.get("Volume", 0.0) or 0.0), 0.0)
    ratio = volume / max(vol_median, 1e-9)
    volume_component = max(0.08, min(ratio, 6.0)) ** float(preset.get("volume_power", 1.75))
    age_minutes = 0.0
    try:
        age_minutes = max(0.0, (latest_time - row.name).total_seconds() / 60.0)
    except Exception:
        pass
    half = max(5.0, float(preset.get("recency_half_life_minutes", 120.0)))
    recency = 0.5 ** (age_minutes / half)
    span = max(float(row.get("High", 0.0)) - float(row.get("Low", 0.0)), 1e-9)
    body = abs(float(row.get("Close", 0.0)) - float(row.get("Open", 0.0))) / span
    conviction = 0.78 + 0.52 * min(max(body, 0.0), 1.0)
    incentive = 0.70 + 0.85 * float(np.clip(side_incentive, 0.0, 1.0))
    return float(max(1e-8, volume_component * recency * conviction * incentive))


def _cluster_price_rows(rows: list[dict[str, Any]], tolerance: float) -> list[dict[str, Any]]:
    if not rows:
        return []
    tol = max(float(tolerance), 1e-8)
    ordered = sorted(rows, key=lambda r: float(r.get("price", 0.0)))
    clusters: list[list[dict[str, Any]]] = []
    for row in ordered:
        p = float(row.get("price", 0.0))
        if not clusters:
            clusters.append([row]); continue
        prev = clusters[-1]
        weight_sum = sum(max(float(x.get("weight", 0.0)), 0.0) for x in prev)
        center = (
            sum(float(x.get("price", 0.0)) * max(float(x.get("weight", 0.0)), 0.0) for x in prev) / weight_sum
            if weight_sum > 0 else float(np.mean([float(x.get("price", 0.0)) for x in prev]))
        )
        if abs(p - center) <= tol:
            prev.append(row)
        else:
            clusters.append([row])
    out = []
    for group in clusters:
        w = sum(max(float(x.get("weight", 0.0)), 0.0) for x in group)
        center = (
            sum(float(x.get("price", 0.0))*max(float(x.get("weight", 0.0)), 0.0) for x in group) / w
            if w > 0 else float(np.mean([float(x.get("price", 0.0)) for x in group]))
        )
        out.append({
            "price": float(center), "weight": float(w), "count": len(group),
            "rows": group, "sources": sorted(set(str(x.get("source", "")) for x in group if x.get("source"))),
        })
    return out


def _mark_major_clusters(clusters: list[dict[str, Any]], quantile: float, minimum: int = 3) -> list[dict[str, Any]]:
    if not clusters:
        return []
    weights = np.asarray([max(float(x.get("weight", 0.0)), 0.0) for x in clusters], dtype=float)
    threshold = float(np.quantile(weights, float(np.clip(quantile, 0.25, 0.95)))) if len(weights) else 0.0
    out = [dict(x, major=bool(float(x.get("weight", 0.0)) >= threshold), major_threshold=threshold) for x in clusters]
    need = min(max(1, int(minimum)), len(out))
    majors = [i for i, x in enumerate(out) if x["major"]]
    if len(majors) < need:
        for i in sorted(range(len(out)), key=lambda j: float(out[j].get("weight", 0.0)), reverse=True)[:need]:
            out[i]["major"] = True
    return out


def _breach_open(guide: pd.DataFrame, level: float, direction: str, tolerance: float) -> dict[str, Any]:
    if guide is None or guide.empty:
        return {"open": level, "timestamp": None, "color": "—", "volume": 0.0, "source": "LEVEL FALLBACK"}
    x = guide.copy()
    direction = str(direction).upper()
    is_green = x["Close"].astype(float) >= x["Open"].astype(float)
    preferred = ~is_green if direction == "DOWN" else is_green
    spans = (x["Low"].astype(float) <= level + tolerance) & (x["High"].astype(float) >= level - tolerance)
    choices = x[spans & preferred]
    source = "PREFERRED BREACH CANDLE"
    if not choices.empty:
        # The Bounce rule is explicitly the *most recent candle open that broke
        # the line*.  When a historical guide candle actually spans the level,
        # recency owns the selection rather than nearest-price scoring.
        best = choices.iloc[-1]
    else:
        choices = x[spans]
        source = "BREACH CANDLE"
        if not choices.empty:
            best = choices.iloc[-1]
        else:
            choices = x[preferred].copy()
            source = "NEAREST COLOR CANDLE"
            if choices.empty:
                choices = x.copy(); source = "NEAREST CANDLE"
            if choices.empty:
                return {"open": level, "timestamp": None, "color": "—", "volume": 0.0, "source": "LEVEL FALLBACK"}
            choices = choices.copy()
            choices["_distance"] = (choices["Open"].astype(float) - level).abs()
            min_dist = float(choices["_distance"].min())
            tied = choices[choices["_distance"] <= min_dist + max(tolerance*0.05,1e-12)]
            best = tied.iloc[-1] if not tied.empty else choices.sort_values("_distance").iloc[0]
    try:
        idx = best.name
    except Exception:
        idx = None
    color = "GREEN" if float(best["Close"]) >= float(best["Open"]) else "RED"
    return {
        "open": float(best["Open"]), "timestamp": None if idx is None else str(idx),
        "color": color, "volume": float(best.get("Volume", 0.0) or 0.0), "source": source,
    }


def _same_color_open_stack(one: pd.DataFrame, level: float, side: str, tolerance: float, max_count: int = 3) -> list[dict[str, Any]]:
    """Return immediate + preceding same-color opens until the opposite color appears."""
    if one is None or one.empty:
        return []
    side = str(side).upper()
    want_green = side == "LONG"
    colors = one["Close"].astype(float) >= one["Open"].astype(float)
    preferred = colors if want_green else ~colors
    spans = (one["Low"].astype(float) <= level + tolerance) & (one["High"].astype(float) >= level - tolerance)
    candidates = one[spans & preferred]
    if candidates.empty:
        candidates = one[preferred].copy()
        if candidates.empty:
            return []
        candidates["_distance"] = (candidates["Open"].astype(float) - level).abs()
        chosen_index = candidates.sort_values("_distance").index[0]
    else:
        chosen_index = candidates.index[-1]
    try:
        pos = one.index.get_loc(chosen_index)
        if isinstance(pos, slice):
            pos = pos.stop - 1
        if not isinstance(pos, (int, np.integer)):
            pos = int(np.asarray(pos).nonzero()[0][-1])
    except Exception:
        return []
    out = []
    for i in range(int(pos), max(-1, int(pos)-max(1, int(max_count))), -1):
        row = one.iloc[i]
        green = float(row["Close"]) >= float(row["Open"])
        if green != want_green:
            break
        out.append({
            "open": float(row["Open"]), "timestamp": str(one.index[i]),
            "color": "GREEN" if green else "RED", "volume": float(row.get("Volume", 0.0) or 0.0),
            "distance_to_level": abs(float(row["Open"]) - level),
        })
    # When shorts take back control, also retain the most recent local peak as a
    # second selling reference, per the user's stack-build rule.
    if side == "SHORT" and len(one):
        lo = max(0, int(pos)-12); window = one.iloc[lo:int(pos)+1]
        if not window.empty:
            peak_i = window["High"].astype(float).idxmax()
            peak = window.loc[peak_i]
            peak_open = float(peak["Open"])
            if not any(abs(float(x["open"]) - peak_open) <= 1e-9 for x in out):
                out.append({
                    "open": peak_open, "timestamp": str(peak_i),
                    "color": "PEAK", "volume": float(peak.get("Volume", 0.0) or 0.0),
                    "distance_to_level": abs(peak_open-level), "source": "RECENT PEAK SELL REFERENCE",
                })
    return out


def _scenario_extreme_stack(major_stops: list[dict[str, Any]], guide: pd.DataFrame, one: pd.DataFrame, direction: str, tolerance: float) -> dict[str, Any]:
    if not major_stops:
        return {"available": False, "reason": "No major stop stack was found inside the selected side of the range."}
    direction = str(direction).upper()
    extreme = min(major_stops, key=lambda x: float(x["price"])) if direction == "DOWN" else max(major_stops, key=lambda x: float(x["price"]))
    level = float(extreme["price"])
    breach = _breach_open(guide, level, direction, tolerance)
    risk = abs(level - float(breach.get("open", level)))
    if risk < tolerance * 0.20:
        risk = max(tolerance * 0.50, level * 0.00002)
    if direction == "DOWN":
        reconvert = level - 2.0*risk
        new_side = "SHORT"
        back_side = "LONG"
        reentry = _same_color_open_stack(one, reconvert, "LONG", tolerance)
    else:
        reconvert = level + 2.0*risk
        new_side = "LONG"
        back_side = "SHORT"
        reentry = _same_color_open_stack(one, reconvert, "SHORT", tolerance)
    return {
        "available": True, "conversion_price": level, "conversion_weight": float(extreme.get("weight", 0.0)),
        "conversion_count": int(extreme.get("count", 0)), "breach_open": float(breach.get("open", level)),
        "breach_candle": breach, "risk_from_breach_open": float(risk), "rr_multiple": 2.0,
        "reconvert_price": float(reconvert), "converted_side": new_side, "reconverted_side": back_side,
        "reentry_open_stack": reentry,
    }


def _build_direction_scenario(
    direction: str,
    start: float,
    low: float,
    high: float,
    major_stops: list[dict[str, Any]],
    counter_tps: list[dict[str, Any]],
    guide: pd.DataFrame,
    one: pd.DataFrame,
    tolerance: float,
    preset: dict[str, Any],
) -> dict[str, Any]:
    direction = str(direction).upper()
    if direction == "DOWN":
        stops = sorted([x for x in major_stops if float(x["price"]) < start + tolerance], key=lambda x: float(x["price"]), reverse=True)
        tps = sorted([x for x in counter_tps if float(x["price"]) < start + tolerance], key=lambda x: float(x["price"]), reverse=True)
    else:
        stops = sorted([x for x in major_stops if float(x["price"]) > start - tolerance], key=lambda x: float(x["price"]))
        tps = sorted([x for x in counter_tps if float(x["price"]) > start - tolerance], key=lambda x: float(x["price"]))
    if not stops:
        return {"available": False, "direction": direction, "reason": f"No major {'long' if direction=='DOWN' else 'short'} stop stack was found beyond the anchor."}

    reserve_factor = float(np.clip(float(preset.get("continuation_reserve", 0.35)), 0.0, 1.5))
    reverse_threshold = float(np.clip(float(preset.get("reversal_threshold", 0.60)), 0.05, 0.95))
    conversion_weight = max(0.05, float(preset.get("conversion_weight", 1.0)))
    tp_weight_factor = max(0.05, float(preset.get("tp_weight", 0.82)))
    current = float(start)
    steps = []
    active_dynamic_tps: list[dict[str, Any]] = []
    total_remaining = sum(float(x.get("weight", 0.0)) for x in stops)
    reversal = None

    for i, stop in enumerate(stops, 1):
        level = float(stop["price"])
        next_stop = float(stops[i]["price"]) if i < len(stops) else None

        # Counter-flow TPs encountered before this stop are kept visible.  On a
        # fall they may reverse the path when volume dominates.  On a squeeze,
        # long TP below the next short stop is explicitly absorbed/no-reversal.
        if direction == "DOWN":
            encountered = [x for x in (tps + active_dynamic_tps) if level < float(x["price"]) <= current + tolerance]
            encountered = sorted(encountered, key=lambda x: float(x["price"]), reverse=True)
        else:
            encountered = [x for x in (tps + active_dynamic_tps) if current - tolerance <= float(x["price"]) < level]
            encountered = sorted(encountered, key=lambda x: float(x["price"]))
        for tp in encountered:
            w = float(tp.get("weight", 0.0)) * tp_weight_factor
            reserve = max(total_remaining, 0.0) * reserve_factor
            ratio = w / max(w + reserve, 1e-12)
            row = {
                "step": len(steps)+1, "event": "SHORT TP → BUY" if direction=="DOWN" else "LONG TP → SELL",
                "price": float(tp["price"]), "weight": w, "counterflow_ratio": ratio,
                "source": tp.get("source", "EXISTING TP STACK"), "reversal": False,
            }
            if direction == "DOWN" and ratio >= reverse_threshold:
                row["reversal"] = True
                row["reason"] = "BUY TP conversion outweighed the remaining long-stop continuation reserve before the next major long stop."
                steps.append(row)
                reversal = dict(row)
                break
            if direction == "UP":
                row["reason"] = "Long TP is below the next short-stop stack; per Bounce Ladder rule it is treated as absorbed counter-flow, not a reversal."
            steps.append(row)
        if reversal is not None:
            break

        breach = _breach_open(guide, level, direction, tolerance)
        open_price = float(breach.get("open", level))
        dynamic_risk = abs(level - open_price)
        if dynamic_risk < tolerance * 0.20:
            dynamic_risk = max(tolerance * 0.50, level * 0.00002)
        converted_weight = float(stop.get("weight", 0.0)) * conversion_weight
        total_remaining = max(0.0, total_remaining - float(stop.get("weight", 0.0)))

        if direction == "DOWN":
            target = level - 2.0*dynamic_risk
            new_side = "SHORT"
            event_name = "LONG STOP → SHORT"
        else:
            target = level + 2.0*dynamic_risk
            new_side = "LONG"
            event_name = "SHORT STOP → LONG"

        step = {
            "step": len(steps)+1, "event": event_name, "price": level,
            "weight": converted_weight, "stack_count": int(stop.get("count", 0)),
            "breach_open": open_price, "breach_candle": breach,
            "risk_from_breach_open": dynamic_risk, "target_2r": target,
            "new_side": new_side, "next_major_stop": next_stop,
            "reversal": False,
        }
        steps.append(step)
        current = level

        dynamic_tp = {
            "price": target, "weight": converted_weight, "source": f"{event_name} 2R RECONVERSION",
            "origin_stop": level, "origin_step": step["step"],
        }
        active_dynamic_tps.append(dynamic_tp)

        if direction == "DOWN":
            if next_stop is None:
                reversal = {
                    "step": len(steps)+1, "event": "LAST LONG STOP SHORT 2R → BUY REVERSAL",
                    "price": target, "weight": converted_weight*tp_weight_factor, "reversal": True,
                    "reason": "All major long stops were breached. Risk is the last breach level to that breaking candle's open; reversal is modeled at the new short's exact 2R cover/BUY conversion.",
                    "origin_stop": level, "breach_open": open_price, "risk_from_breach_open": dynamic_risk,
                }
                steps.append(reversal); break
            if target > next_stop + tolerance:
                reversal = {
                    "step": len(steps)+1, "event": "SHORT 2R → BUY GAP REVERSAL",
                    "price": target, "weight": converted_weight*tp_weight_factor, "reversal": True,
                    "reason": "The converted short reaches its 2R BUY conversion before price can reach the next major long stop; the fall-off path reverses here.",
                    "origin_stop": level, "next_major_stop": next_stop,
                    "breach_open": open_price, "risk_from_breach_open": dynamic_risk,
                }
                steps.append(reversal); break
        else:
            if next_stop is None:
                reversal = {
                    "step": len(steps)+1, "event": "LAST SHORT STOP LONG 2R → SELL REVERSAL",
                    "price": target, "weight": converted_weight*tp_weight_factor, "reversal": True,
                    "reason": "All major short stops were breached. Risk is the last breach level to that breaking candle's open; reversal is modeled at the new long's exact 2R TP/SELL conversion.",
                    "origin_stop": level, "breach_open": open_price, "risk_from_breach_open": dynamic_risk,
                }
                steps.append(reversal); break
            if target < next_stop - tolerance:
                steps.append({
                    "step": len(steps)+1, "event": "LONG 2R → SELL (ABSORBED)",
                    "price": target, "weight": converted_weight*tp_weight_factor, "reversal": False,
                    "reason": "Long TP sits below the next short stop. Bounce Ladder keeps the squeeze path active and treats this SELL conversion as absorbed by the unresolved short-stop BUY stack.",
                    "origin_stop": level, "next_major_stop": next_stop,
                })

    return {
        "available": True, "direction": direction, "steps": steps, "reversal": reversal,
        "major_stop_count": len(stops),
        "major_stops_breached": sum(1 for x in steps if x.get("event") in ("LONG STOP → SHORT", "SHORT STOP → LONG")),
        "steps_before_reversal": len(steps),
    }


def analyze_bounce_market_stack(
    ticker: str,
    low: float,
    high: float,
    start: float | None = None,
    analysis_timeframe: str = "5m",
    preset_name: str = "Balanced · Volume + Incentive",
    preset_override: dict[str, Any] | None = None,
    cascade_profile: dict[str, Any] | None = None,
    bins: int = 28,
) -> dict[str, Any]:
    """Range-bounded, market-aware fall-off + squeeze Bounce Ladder.

    Initial participant stacks are inferred from 1m GREEN/RED candle opens and
    heavily volume weighted.  Existing Cascade auto-fill supplies the same
    incentive-aware risk ladder.  Once a stop actually converts, the *breaking
    candle open* becomes the new position's risk reference and exact 2R controls
    its reconversion, which is the Bounce-specific behavior requested by the user.
    """
    try:
        low = float(low); high = float(high)
    except Exception:
        return {"available": False, "reason": "Range low/high must be numeric."}
    if high <= low:
        return {"available": False, "reason": "Range high must be greater than range low."}
    tf = str(analysis_timeframe or "5m").lower()
    if tf not in ("1m", "5m", "15m", "30m"):
        return {"available": False, "reason": "Bounce stack timeframe must be 1m, 5m, 15m or 30m."}
    ticker = str(ticker or "").upper().strip()
    if not ticker:
        return {"available": False, "reason": "Ticker is required."}

    preset = bounce_stack_preset(preset_name)
    if isinstance(preset_override, dict):
        preset.update({k:v for k,v in preset_override.items() if v is not None})
    # A saved Volume Pressure profile remains authoritative for the Cascade
    # controls it actually stores.  Bounce-specific volume/major-stack controls
    # still come from the selected Bounce preset.
    if isinstance(cascade_profile, dict) and cascade_profile:
        try:
            preset["reversal_threshold"] = float(cascade_profile.get("reversal_pct", float(preset.get("reversal_threshold",0.60))*100.0)) / 100.0
        except Exception:
            pass
        try:
            preset["continuation_reserve"] = float(cascade_profile.get("continuation_reserve_factor", float(cascade_profile.get("continuation_reserve_pct", float(preset.get("continuation_reserve",0.35))*100.0))/100.0))
        except Exception:
            pass
        unit = str(cascade_profile.get("time_unit", "Hours") or "Hours")
        try:
            if unit == "Minutes":
                preset["lookback_minutes"] = float(cascade_profile.get("time_window_minutes_control", preset.get("lookback_minutes",360)) or preset.get("lookback_minutes",360))
                preset["recency_half_life_minutes"] = float(cascade_profile.get("time_half_minutes_control", preset.get("recency_half_life_minutes",120)) or preset.get("recency_half_life_minutes",120))
            else:
                preset["lookback_minutes"] = 60.0*float(cascade_profile.get("time_window_hours_control", float(preset.get("lookback_minutes",360))/60.0) or float(preset.get("lookback_minutes",360))/60.0)
                preset["recency_half_life_minutes"] = 60.0*float(cascade_profile.get("time_half_hours_control", float(preset.get("recency_half_life_minutes",120))/60.0) or float(preset.get("recency_half_life_minutes",120))/60.0)
        except Exception:
            pass

    import market_data as yf
    from volume_positioning import autofill_stack_cascade_standard, CASCADE_STANDARD_RISK_LADDER

    lookback_minutes = max(60, min(2880, int(preset.get("lookback_minutes", 360))))
    one = yf.download(ticker, period="7d", interval="1m", prepost=True, auto_adjust=True, progress=False, threads=False)
    one = _flat_market_frame(one, ticker)
    daily = yf.download(ticker, period="6mo", interval="1d", prepost=False, auto_adjust=True, progress=False, threads=False)
    daily = _flat_market_frame(daily, ticker)
    if one.empty:
        return {"available": False, "reason": f"No 1m history was available for {ticker}."}
    if isinstance(one.index, pd.DatetimeIndex):
        latest = one.index.max()
        try:
            recent = one.loc[one.index >= latest - pd.Timedelta(minutes=lookback_minutes)].copy()
        except Exception:
            recent = one.tail(min(len(one), lookback_minutes)).copy()
    else:
        recent = one.tail(min(len(one), lookback_minutes)).copy()
    if len(recent) < 20:
        return {"available": False, "reason": "Not enough recent 1m candles to build the Bounce stack."}

    spot = float(recent["Close"].iloc[-1])
    anchor = float(start if start is not None else spot)
    if not (low <= anchor <= high):
        return {"available": False, "reason": f"Starting/anchor price {anchor:.4f} must be inside the selected range {low:.4f}–{high:.4f}."}

    analysis_frame = _resample_market_frame(recent, tf)
    atr = _atr_value(analysis_frame)
    width = high-low
    tolerance = max(width*0.0005, atr*float(preset.get("merge_atr_fraction", 0.08)), anchor*0.00002, 1e-6)
    if isinstance(cascade_profile, dict) and cascade_profile:
        try:
            saved_tol = float(cascade_profile.get("merge_tolerance", cascade_profile.get("tolerance", 0.0)) or 0.0)
            if saved_tol > 0:
                tolerance = max(tolerance, saved_tol)
        except Exception:
            pass

    # 5-second guides are used only for XAUUSD breach-open precision.  Initial
    # long/short stack population remains based on the requested 1m candle opens.
    guide = recent
    guide_resolution = "1m"
    if bool(preset.get("use_xau_5s", True)) and yf.is_spot_gold(ticker):
        try:
            sub = yf.download_subminute(ticker, interval="5s", lookback_hours=min(48.0, max(1.0, lookback_minutes/60.0)))
            sub = _flat_market_frame(sub, ticker)
            if not sub.empty:
                guide = sub; guide_resolution = "5s"
        except Exception:
            pass

    profile_ladder = _profile_absolute_ladder(cascade_profile, anchor)
    base_ladder = profile_ladder or list(CASCADE_STANDARD_RISK_LADDER)
    stage_count = max(4, min(20, int((cascade_profile or {}).get("stage_count", preset.get("stage_count", 10)) or 10)))

    fall_auto = autofill_stack_cascade_standard(
        ticker=ticker, anchor_price=anchor, anchor_kind="DOWNSIDE FLUSH · BOUNCE RANGE",
        stage_count=stage_count, time_window_value=float(lookback_minutes), time_window_unit="Minutes",
        time_half_life_value=float(preset.get("recency_half_life_minutes", 120.0)),
        max_risks_per_stage=5, risk_ladder=base_ladder, current_price=anchor,
        base_frame=one, daily_frame=daily, bins=int(bins), calibration_timeframe=tf,
        volatility_normalize_xau=True, xau_atr_fraction=float((cascade_profile or {}).get("xau_atr_fraction", 0.33) or 0.33),
    )
    rise_auto = autofill_stack_cascade_standard(
        ticker=ticker, anchor_price=anchor, anchor_kind="UPSIDE SQUEEZE · BOUNCE RANGE",
        stage_count=stage_count, time_window_value=float(lookback_minutes), time_window_unit="Minutes",
        time_half_life_value=float(preset.get("recency_half_life_minutes", 120.0)),
        max_risks_per_stage=5, risk_ladder=base_ladder, current_price=anchor,
        base_frame=one, daily_frame=daily, bins=int(bins), calibration_timeframe=tf,
        volatility_normalize_xau=True, xau_atr_fraction=float((cascade_profile or {}).get("xau_atr_fraction", 0.33) or 0.33),
    )
    if not fall_auto.get("available") or not rise_auto.get("available"):
        reason = fall_auto.get("reason") if not fall_auto.get("available") else rise_auto.get("reason")
        return {"available": False, "reason": f"Cascade incentive auto-fill unavailable: {reason}"}

    fall_long_ctx = _auto_side_context(fall_auto, "LONG", base_ladder)
    fall_short_ctx = _auto_side_context(fall_auto, "SHORT", base_ladder)
    rise_long_ctx = _auto_side_context(rise_auto, "LONG", base_ladder)
    rise_short_ctx = _auto_side_context(rise_auto, "SHORT", base_ladder)

    # Use the mean of both directional contexts for the original participant
    # map; the directional scenario still receives its own incentive/weight boost.
    long_ctx = {
        "risk_values": sorted(set(fall_long_ctx["risk_values"] + rise_long_ctx["risk_values"])),
        "incentive": float(np.clip((fall_long_ctx["incentive"] + rise_long_ctx["incentive"])/2.0, 0.0, 1.0)),
    }
    short_ctx = {
        "risk_values": sorted(set(fall_short_ctx["risk_values"] + rise_short_ctx["risk_values"])),
        "incentive": float(np.clip((fall_short_ctx["incentive"] + rise_short_ctx["incentive"])/2.0, 0.0, 1.0)),
    }

    inside = recent[(recent["High"].astype(float) >= low) & (recent["Low"].astype(float) <= high)].copy()
    if inside.empty:
        return {"available": False, "reason": "No recent 1m candles overlap the selected range."}
    vol_nonzero = inside.loc[inside["Volume"] > 0, "Volume"]
    vol_median = max(float(vol_nonzero.median()) if not vol_nonzero.empty else 1.0, 1e-9)
    latest_time = inside.index.max() if isinstance(inside.index, pd.DatetimeIndex) else None

    long_rows=[]; short_rows=[]
    for idx,row in inside.iterrows():
        o=float(row["Open"]); c=float(row["Close"])
        if not (low <= o <= high):
            continue
        pos = float(np.clip((o-low)/width, 0.0, 1.0))
        green = c >= o
        if green:
            location_incentive = 1.0-pos  # lower-range green opens get more long incentive
            incentive = float(np.clip(0.70*long_ctx["incentive"] + 0.30*location_incentive, 0.0, 1.0))
            risk = _choose_incentive_risk(long_ctx, incentive)
            weight = _candidate_weight(row, latest_time, vol_median, preset, incentive)
            stop=o-risk; tp=o+2.0*risk
            long_rows.append({
                "timestamp":str(idx),"side":"LONG","entry":o,"risk":risk,"stop":stop,"tp":tp,
                "price":stop,"weight":weight,"volume":float(row.get("Volume",0) or 0),"incentive":incentive,
                "source":"1m GREEN OPEN → LONG STOP",
            })
        else:
            location_incentive = pos  # upper-range red opens get more short incentive
            incentive = float(np.clip(0.70*short_ctx["incentive"] + 0.30*location_incentive, 0.0, 1.0))
            risk = _choose_incentive_risk(short_ctx, incentive)
            weight = _candidate_weight(row, latest_time, vol_median, preset, incentive)
            stop=o+risk; tp=o-2.0*risk
            short_rows.append({
                "timestamp":str(idx),"side":"SHORT","entry":o,"risk":risk,"stop":stop,"tp":tp,
                "price":stop,"weight":weight,"volume":float(row.get("Volume",0) or 0),"incentive":incentive,
                "source":"1m RED OPEN → SHORT STOP",
            })

    if not long_rows or not short_rows:
        return {"available": False, "reason": "The selected range did not contain enough both-color 1m opens to infer long and short stacks."}

    long_stop_events=[{**x,"price":float(x["stop"])} for x in long_rows if low <= float(x["stop"]) <= high]
    short_stop_events=[{**x,"price":float(x["stop"])} for x in short_rows if low <= float(x["stop"]) <= high]
    short_tp_events=[{**x,"price":float(x["tp"]),"source":"1m RED OPEN → SHORT 2R TP"} for x in short_rows if low <= float(x["tp"]) <= high]
    long_tp_events=[{**x,"price":float(x["tp"]),"source":"1m GREEN OPEN → LONG 2R TP"} for x in long_rows if low <= float(x["tp"]) <= high]

    long_stops=_mark_major_clusters(_cluster_price_rows(long_stop_events,tolerance),float(preset.get("major_weight_quantile",0.65)),int(preset.get("min_major_stacks",3)))
    short_stops=_mark_major_clusters(_cluster_price_rows(short_stop_events,tolerance),float(preset.get("major_weight_quantile",0.65)),int(preset.get("min_major_stacks",3)))
    short_tps=_cluster_price_rows(short_tp_events,tolerance)
    long_tps=_cluster_price_rows(long_tp_events,tolerance)
    major_long=[x for x in long_stops if x.get("major") and float(x["price"]) < anchor+tolerance]
    major_short=[x for x in short_stops if x.get("major") and float(x["price"]) > anchor-tolerance]

    # Directional incentive boosts affect stop-conversion weight, not the exact
    # breach-open risk.  Once a stop converts, candle open owns risk by design.
    fall_preset=dict(preset)
    rise_preset=dict(preset)
    fall_preset["conversion_weight"] = float(preset.get("conversion_weight",1.0))*(1.0+float(preset.get("downside_incentive_boost",0.0)))
    rise_preset["conversion_weight"] = float(preset.get("conversion_weight",1.0))*(1.0+float(preset.get("upside_incentive_boost",0.0)))
    fall=_build_direction_scenario("DOWN",anchor,low,high,major_long,short_tps,guide,inside,tolerance,fall_preset)
    rise=_build_direction_scenario("UP",anchor,low,high,major_short,long_tps,guide,inside,tolerance,rise_preset)
    bottom=_scenario_extreme_stack(major_long,guide,inside,"DOWN",tolerance)
    top=_scenario_extreme_stack(major_short,guide,inside,"UP",tolerance)

    green_vol=float(inside.loc[inside["Close"]>=inside["Open"],"Volume"].sum())
    red_vol=float(inside.loc[inside["Close"]<inside["Open"],"Volume"].sum())
    total_vol=max(green_vol+red_vol,1e-12)
    tf_last=float(analysis_frame["Close"].iloc[-1]) if not analysis_frame.empty else anchor
    tf_first=float(analysis_frame["Open"].iloc[max(0,len(analysis_frame)-min(len(analysis_frame),8))]) if not analysis_frame.empty else anchor
    trend_pct=(tf_last/tf_first-1.0)*100.0 if tf_first else 0.0

    risk_table=[]
    for scenario_name,auto in (("Fall-off",fall_auto),("Squeeze",rise_auto)):
        for stage_i,row in enumerate(auto.get("stage_specs",[]) or [],1):
            risk_table.append({
                "scenario":scenario_name,"stage":stage_i,"side":row.get("side"),
                "risk_values":list(row.get("risk_values",[]) or []),
                "side_incentive_score":row.get("side_incentive_score"),
                "target_risk_ladder_pct":row.get("target_risk_ladder_pct"),
            })

    return {
        "available":True,"ticker":ticker,"timeframe":tf,"range_low":low,"range_high":high,"anchor":anchor,
        "spot":spot,"range_width":width,"preset_name":preset_name,"preset":preset,
        "guide_resolution":guide_resolution,"guide_source":"Dukascopy XAUUSD ticks" if guide_resolution=="5s" else "1m provider candles",
        "lookback_minutes":lookback_minutes,"analysis_atr":atr,"merge_tolerance":tolerance,
        "green_volume_share":green_vol/total_vol,"red_volume_share":red_vol/total_vol,"trend_pct_recent":trend_pct,
        "long_open_count":len(long_rows),"short_open_count":len(short_rows),
        "long_stop_clusters":long_stops,"short_stop_clusters":short_stops,
        "major_long_stops":major_long,"major_short_stops":major_short,
        "short_tp_clusters":short_tps,"long_tp_clusters":long_tps,
        "fall_off":fall,"squeeze":rise,"bottom_stack":bottom,"top_stack":top,
        "fall_autofill":fall_auto,"rise_autofill":rise_auto,"incentive_risk_table":risk_table,
        "method_note":(
            "Initial stacks use every recent 1m GREEN open as a LONG candidate and every RED open as a SHORT candidate inside the chosen range. "
            "Candidate weight is volume-heavy, then recency/body conviction and the same Cascade side-incentive logic select the risk tier. "
            "When a stop converts, preset risk no longer owns that new position: the open of the candle that broke the level becomes the risk reference, and exact 2R sets the reconversion. "
            "For XAUUSD, recent Dukascopy ticks are aggregated to 5-second guide candles when available so breach-open selection is more precise. "
            "DOWN: if a converted short reaches its 2R BUY conversion before the next major long stop, the model reverses; after the final major long stop it always models reversal at that short 2R. "
            "UP: a long TP below the next short stop is treated as absorbed/no-reversal; after the final major short stop the model reverses at that new long's 2R SELL conversion."
        ),
        "limitations":[
            "Broker stop books are not directly observable; these are inferred participant stacks from candle opens, volume/liquidity proxies and modeled risk.",
            "Dukascopy XAUUSD volume is decentralized best-price tick volume, not centralized futures volume.",
            "A news gap or fresh liquidity can invalidate the selected range and inferred conversion sequence.",
        ],
    }
