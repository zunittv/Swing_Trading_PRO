"""Desktop preset scoring and structural entry math, with no UI dependency."""
from __future__ import annotations
from typing import Any
import math
import numpy as np
COMPACT_BUILTINS: dict[str, dict[str, Any]] = {
    "Auto / Best Composite": {
        "base_preset": "Trend Pullback Swing", "family": "auto", "direction": "AUTO",
        "focus_tf": "15m", "chart_tf": "15m", "vp_intervals": ["5m", "15m", "30m", "1h"],
        "description": "Lets multi-timeframe alignment, Volume Pressure and structure choose the cleaner side.",
    },
    "MACD Daily Turn": {
        "base_preset": "Early Reversal / Mean Reversion", "family": "macd_daily", "direction": "AUTO",
        "focus_tf": "1D", "chart_tf": "30m", "vp_intervals": ["15m", "30m", "1h"],
        "description": "Daily/4H MACD recovery or rollover with lower-timeframe entry structure.",
    },
    "Growth Pullback": {
        "base_preset": "Trend Pullback Swing", "family": "growth_pullback", "direction": "LONG",
        "focus_tf": "4h", "chart_tf": "15m", "vp_intervals": ["15m", "30m", "1h"],
        "description": "Constructive higher-timeframe trend with a controlled momentum reset and improving entry location.",
    },
    "Mean Reversion": {
        "base_preset": "Early Reversal / Mean Reversion", "family": "mean_reversion", "direction": "AUTO",
        "focus_tf": "30m", "chart_tf": "15m", "vp_intervals": ["5m", "15m", "30m"],
        "description": "Looks for stretched RSI/location with improving reversal structure and nearby conversion levels.",
    },
    "Trend Pullback Swing": {
        "base_preset": "Trend Pullback Swing", "family": "trend_pullback", "direction": "LONG",
        "focus_tf": "4h", "chart_tf": "15m", "vp_intervals": ["15m", "30m", "1h"],
        "description": "2–8 week pullback entry inside an established constructive trend.",
    },
    "Momentum Breakout": {
        "base_preset": "Momentum Breakout", "family": "momentum", "direction": "AUTO",
        "focus_tf": "15m", "chart_tf": "5m", "vp_intervals": ["5m", "15m", "30m"],
        "description": "Acceleration / breakout setup with closer pressure and stop-conversion levels.",
    },
    "Opening Drive / First Pullback": {
        "base_preset": "Opening Drive / First Pullback", "family": "opening_drive", "direction": "AUTO",
        "focus_tf": "15m", "chart_tf": "5m", "vp_intervals": ["5m", "15m"],
        "description": "Intraday impulse followed by the first controlled retrace and renewed participation.",
    },
    "Squeeze / Stop-Conversion": {
        "base_preset": "Squeeze / Stop-Conversion", "family": "squeeze", "direction": "AUTO",
        "focus_tf": "15m", "chart_tf": "5m", "vp_intervals": ["5m", "15m", "30m"],
        "description": "Prioritizes stacked stop/TP conversions, GEX walls and pressure-cluster asymmetry.",
    },
    "XAUUSD Intraday": {
        "base_preset": "XAUUSD Intraday", "family": "xau_intraday", "direction": "AUTO",
        "focus_tf": "15m", "chart_tf": "5m", "vp_intervals": ["5m", "15m", "30m", "1h"],
        "description": "Spot-gold intraday structure using the app's non-Yahoo XAUUSD route and reference GEX layer.",
    },
}


def _num(v: Any, default: float = 0.0) -> float:
    try:
        x = float(v)
        return x if math.isfinite(x) else default
    except Exception:
        return default


def _custom_strategies(cfg: dict) -> dict[str, dict]:
    raw = cfg.get("compact_custom_strategies", {}) or {}
    out: dict[str, dict] = {}
    if isinstance(raw, list):
        raw = {str(x.get("name")): x for x in raw if isinstance(x, dict) and x.get("name")}
    if isinstance(raw, dict):
        for name, row in raw.items():
            if not isinstance(row, dict):
                continue
            spec = dict(COMPACT_BUILTINS.get(str(row.get("template") or "Auto / Best Composite"), COMPACT_BUILTINS["Auto / Best Composite"]))
            spec.update({k: v for k, v in row.items() if k != "name"})
            spec["custom"] = True
            out[str(name)] = spec
    return out


def compact_strategies(cfg: dict) -> dict[str, dict]:
    out = {k: dict(v) for k, v in COMPACT_BUILTINS.items()}
    out.update(_custom_strategies(cfg))
    return out


def _direction_from_analysis(spec: dict, mtf: dict, vp_results: dict[str, dict]) -> str:
    fixed = str(spec.get("direction", "AUTO")).upper()
    if fixed in ("LONG", "SHORT"):
        return fixed
    score = 0.0
    count = 0
    for vp in vp_results.values():
        if not vp.get("available", True):
            continue
        score += _num(vp.get("pressure_score")); count += 1
    if count and abs(score / count) >= 12:
        return "LONG" if score > 0 else "SHORT"
    alignment = _num(mtf.get("alignment_score"), 50)
    return "LONG" if alignment >= 50 else "SHORT"

def _strategy_fit(spec: dict, mtf: dict, vp_results: dict[str, dict], direction: str) -> tuple[float, list[str]]:
    by_tf = {str(r.get("timeframe")): r for r in mtf.get("timeframes", []) or []}
    focus = by_tf.get(str(spec.get("focus_tf"))) or (mtf.get("timeframes") or [{}])[0]
    score = 50.0
    reasons: list[str] = []
    align = _num(mtf.get("alignment_score"), 50)
    score += (align - 50) * (0.35 if direction == "LONG" else -0.35)
    rsi = _num(focus.get("rsi14"), 50)
    hist = _num(focus.get("macd_hist"), 0)
    family = str(spec.get("family", "auto"))
    if family == "mean_reversion":
        if direction == "LONG":
            score += 18 if rsi <= 38 else 8 if rsi <= 45 else -8
        else:
            score += 18 if rsi >= 62 else 8 if rsi >= 55 else -8
        reasons.append(f"{spec.get('focus_tf')} RSI {rsi:.1f}")
    elif family in ("macd_daily", "growth_pullback", "trend_pullback"):
        if direction == "LONG":
            score += 12 if hist >= -0.25 else -5
        else:
            score += 12 if hist <= 0.25 else -5
        reasons.append(f"{spec.get('focus_tf')} MACD hist {hist:+.3f}")
    elif family in ("momentum", "opening_drive"):
        rv = _num(focus.get("completed_bar_rvol"), 1)
        score += min(16, max(-5, (rv - 1) * 18))
        reasons.append(f"{spec.get('focus_tf')} RVOL {rv:.2f}x")
    vp_scores = [_num(v.get("pressure_score")) for v in vp_results.values() if v.get("available", True)]
    if vp_scores:
        avg = float(np.mean(vp_scores))
        score += np.clip(avg * (0.20 if direction == "LONG" else -0.20), -18, 18)
        reasons.append(f"Volume Pressure avg {avg:+.1f}")
    reasons.append(f"MTF alignment {align:.1f}")
    return round(float(np.clip(score, 0, 100)), 1), reasons

def finite(value, default=0.0):
    try:
        x = float(value)
        return x if math.isfinite(x) else default
    except (ValueError, TypeError):
        return default

def build_entry_choices(analysis: dict, risk_usd: float, rr: float, unit_value: float = 1.0) -> list[dict]:
    """Generate structural entry candidates from one frozen analysis snapshot."""
    spot = finite(analysis.get('price'))
    if spot <= 0 or risk_usd <= 0 or unit_value <= 0:
        return []
    risk_info = analysis.get('risk') or {}
    atr = max(finite(risk_info.get('atr')), spot * 0.0025)
    levels = sorted({round(finite(c.get('price')), 6) for c in (analysis.get('clusters') or []) if finite(c.get('price')) > 0})
    choices = []
    for side in ('LONG', 'SHORT'):
        if side == 'LONG':
            anchors = sorted((x for x in levels if x <= spot), reverse=True)[:3] or [spot - 0.5 * atr, spot - atr]
        else:
            anchors = sorted((x for x in levels if x >= spot))[:3] or [spot + 0.5 * atr, spot + atr]
        for index, anchor in enumerate(anchors):
            entry = float(anchor)
            distance = max(atr * 1.15, abs(spot - entry) * 0.55, entry * 0.001)
            stop = entry - distance if side == 'LONG' else entry + distance
            target = entry + max(1.0, rr) * distance if side == 'LONG' else entry - max(1.0, rr) * distance
            if target <= 0 or stop <= 0:
                continue
            units = math.floor((risk_usd / distance / unit_value) * 100) / 100
            choices.append({
                'id': f'{side}-{index + 1}', 'direction': side,
                'style': ['Nearest conversion', 'Deeper structural entry', 'Extended pullback'][min(index, 2)],
                'entry': round(entry, 8), 'stop': round(stop, 8), 'target': round(target, 8),
                'risk_per_unit': round(distance, 4), 'rr': round(abs(target - entry) / distance, 2),
                'units': max(0, units), 'risk_usd': round(units * distance * unit_value, 2),
                'status': 'Research candidate — confirmation required',
                'source': 'MTF support/resistance and modeled conversion clusters',
            })
    return choices

def preset_comparison(flow, cfg):
    """Reuse only the requested evidence. Never treat missing bars as neutral votes."""

    mtf = flow.get("mtf") or {}
    frames = {r["timeframe"]: r for r in mtf.get("timeframes", []) if r.get("timeframe")}
    available = {k: v for k, v in (flow.get("volume_pressure") or {}).items()
                 if isinstance(v, dict) and v.get("available", True) and _num(v.get("pressure_score"),None) is not None}
    rows = []
    for name, spec in compact_strategies(cfg).items():
        if spec.get("family") == "xau_intraday" and flow.get("ticker") != "XAUUSD":
            continue
        focus = spec.get("focus_tf", "15m")
        required = list(dict.fromkeys(spec.get("vp_intervals") or ["15m"]))
        missing = [tf for tf in required if tf not in available]
        problems = []
        if missing:
            problems.append("Missing pressure " + ", ".join(missing))
        if _num(mtf.get("alignment_score"),None) is None:
            problems.append("Missing alignment")
        field = {"mean_reversion":"rsi14", "macd_daily":"macd_hist", "growth_pullback":"macd_hist",
                 "trend_pullback":"macd_hist", "momentum":"completed_bar_rvol",
                 "opening_drive":"completed_bar_rvol"}.get(spec.get("family"))
        if focus not in frames or (field and _num(frames[focus].get(field),None) is None):
            problems.append(f"Missing {focus} technicals")
        side, fit = "—", None
        if problems:
            evidence = problems
        else:
            pressure = {tf: available[tf] for tf in required}
            side = _direction_from_analysis(spec, mtf, pressure)
            fit, evidence = _strategy_fit(spec, mtf, pressure, side)
        rows.append({"Strategy": name, "Bias": side, "Fit /100": fit, "Focus": focus,
                     "Pressure intervals": ", ".join(required), "Evidence": " · ".join(evidence)})
    return rows
