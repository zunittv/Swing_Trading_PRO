
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any


@dataclass
class DailySwingPlan:
    setup_type: str
    status: str
    preferred_entry: str
    entry_low: float
    entry_high: float
    breakout_entry: float
    hard_stop: float
    trailing_exit: float
    target1: float
    target2: float
    rr_target1: float
    rr_target2: float
    risk_per_share: float
    atr: float
    atr_pct: float
    note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _get(obj: Any, key: str, default: float = 0.0):
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _f(value, default=0.0) -> float:
    try:
        return float(value)
    except Exception:
        return float(default)


def build_daily_swing_plan(day: Any, four: Any | None = None, setup_type: str = "momentum") -> DailySwingPlan:
    """
    Build a daily swing plan from the app's 1D timeframe result.

    The plan is intentionally ATR + structure based:
    - Pullback entry = nearest daily support / EMA confluence.
    - Breakout entry = 20-bar resistance + small ATR confirmation buffer.
    - Hard stop = below the pullback zone / structural support with ATR room.
    - Target 1 = nearby resistance when it offers enough R, otherwise ~1.25R.
    - Target 2 = at least ~2R and beyond Target 1.
    - Trailing exit = daily EMA20 minus a small ATR buffer.

    This is a research framework, not a guaranteed execution price.
    """
    price = max(0.01, _f(_get(day, "price", 0.0)))
    atr = max(_f(_get(day, "atr", _get(day, "atr14", 0.0))), price * 0.005)
    atr_pct = atr / price * 100.0 if price else 0.0

    ema20 = max(0.01, _f(_get(day, "ema20", price)))
    ema50 = max(0.01, _f(_get(day, "ema50", ema20)))
    support = max(0.01, _f(_get(day, "support20", min(price, ema20))))
    resistance = max(0.01, _f(_get(day, "resistance20", price + atr)))
    daily_score = _f(_get(day, "score", 0.0))
    rsi14 = _f(_get(day, "rsi14", 50.0))

    four_score = _f(_get(four, "score", 0.0)) if four is not None else 0.0
    four_macd_hist = _f(_get(four, "macd_hist", 0.0)) if four is not None else 0.0

    # Pick the nearest meaningful support at/below the market.
    support_candidates = [x for x in (support, ema20, ema50) if x > 0 and x <= price + 0.35 * atr]
    if support_candidates:
        anchor = max([x for x in support_candidates if x <= price] or support_candidates)
    else:
        anchor = min(price, ema20)

    # Pullback setups get a slightly wider zone because reversal entries often retest.
    if setup_type == "growth_pullback":
        entry_low = anchor - 0.30 * atr
        entry_high = anchor + 0.25 * atr
    elif setup_type == "momentum_early":
        entry_low = anchor - 0.25 * atr
        entry_high = anchor + 0.18 * atr
    else:
        entry_low = anchor - 0.22 * atr
        entry_high = anchor + 0.22 * atr

    entry_low = max(0.01, entry_low)
    entry_high = max(entry_low + 0.01, entry_high)
    entry_mid = (entry_low + entry_high) / 2.0

    # Confirmation trigger above established daily resistance.
    breakout_entry = resistance + 0.08 * atr

    # Structural support is only used if it is reasonably close; otherwise
    # a distant 20-bar low would make the stop uselessly wide.
    structural_floor = anchor
    if support <= anchor and (anchor - support) <= 1.25 * atr:
        structural_floor = min(structural_floor, support)
    if ema50 <= anchor and (anchor - ema50) <= 1.00 * atr:
        structural_floor = min(structural_floor, ema50)

    raw_stop = min(entry_low - 0.55 * atr, structural_floor - 0.30 * atr)
    # Keep the initial stop within a practical ATR envelope.
    hard_stop = max(0.01, max(raw_stop, entry_mid - 2.0 * atr))
    if hard_stop >= entry_low:
        hard_stop = max(0.01, entry_low - 0.60 * atr)

    risk = max(0.01, entry_mid - hard_stop)

    structural_rr = (resistance - entry_mid) / risk if resistance > entry_mid else 0.0
    if structural_rr >= 0.90:
        target1 = resistance
    else:
        target1 = entry_mid + 1.25 * risk

    target1 = max(target1, entry_mid + 0.75 * atr)
    target2 = max(entry_mid + 2.00 * risk, target1 + 0.75 * atr)

    # Daily-close trailing exit; it will rise automatically as EMA20 rises.
    trailing_exit = max(hard_stop, ema20 - 0.25 * atr)

    rr1 = max(0.0, (target1 - entry_mid) / risk)
    rr2 = max(0.0, (target2 - entry_mid) / risk)

    if price <= hard_stop:
        status = "INVALIDATED / BELOW HARD STOP"
    elif entry_low <= price <= entry_high:
        status = "IN PULLBACK ENTRY ZONE"
    elif price >= breakout_entry:
        status = "BREAKOUT ACTIVE"
    elif price < entry_low:
        status = "BELOW ENTRY ZONE — WAIT FOR REVERSAL"
    else:
        status = "WAIT / BETWEEN ENTRY AND BREAKOUT"

    # Preferred entry route.
    if setup_type == "growth_pullback":
        preferred = "Pullback zone after reversal confirmation"
    elif setup_type == "momentum_early":
        if entry_low <= price <= entry_high:
            preferred = "Early pullback / support retest zone"
        elif price > entry_high:
            preferred = "Wait for first pullback / retest — do not chase"
        else:
            preferred = "Wait for reclaim into early pullback zone"
    elif price >= breakout_entry and daily_score >= 7.0 and four_score >= 6.0:
        preferred = "Breakout / retest"
    elif price > entry_high + 0.75 * atr:
        preferred = "Wait for pullback or breakout"
    else:
        preferred = "Pullback zone"

    notes = []
    if four_score >= 7.5:
        notes.append("4H alignment supports the daily setup")
    elif four is not None and four_score < 5.0:
        notes.append("4H confirmation is weak")
    if four is not None and four_macd_hist > 0:
        notes.append("4H MACD histogram is positive")
    if rsi14 >= 75:
        notes.append("daily RSI is extended")
    elif rsi14 <= 45:
        notes.append("daily RSI is reset / early")
    notes.append("hard stop is structural + ATR based")
    notes.append("trail on a daily close below EMA20 minus 0.25 ATR")

    return DailySwingPlan(
        setup_type=setup_type,
        status=status,
        preferred_entry=preferred,
        entry_low=round(entry_low, 4),
        entry_high=round(entry_high, 4),
        breakout_entry=round(breakout_entry, 4),
        hard_stop=round(hard_stop, 4),
        trailing_exit=round(trailing_exit, 4),
        target1=round(target1, 4),
        target2=round(target2, 4),
        rr_target1=round(rr1, 2),
        rr_target2=round(rr2, 2),
        risk_per_share=round(risk, 4),
        atr=round(atr, 4),
        atr_pct=round(atr_pct, 2),
        note=" · ".join(notes),
    )
