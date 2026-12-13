
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import math
import time

import numpy as np
import pandas as pd
import market_data as yf

NY = ZoneInfo("America/New_York")
BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
STATE = DATA / "position_drawdown_state.json"
REF_CACHE = DATA / "position_reference_cache.json"
DATA.mkdir(exist_ok=True)


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2), encoding="utf-8")
    tmp.replace(path)


def _num(v, default=0.0):
    try:
        x = float(v)
        return x if np.isfinite(x) else default
    except Exception:
        return default


def get_reference_snapshot(ticker: str, cache_seconds: int = 60) -> dict:
    """Return day open/high plus a price fallback. Cache prevents 5-second polling from hammering Yahoo."""
    ticker = ticker.upper().strip()
    cache = _load(REF_CACHE, {})
    row = cache.get(ticker, {})
    try:
        ts = float(row.get("cached_epoch", 0))
    except Exception:
        ts = 0
    if row and time.time() - ts <= max(5, cache_seconds):
        return row

    open_price = high = price = 0.0
    timestamp = datetime.now(NY).isoformat(timespec="seconds")
    source = "Yahoo"
    try:
        t = yf.Ticker(ticker)
        intraday = t.history(period="1d", interval="1m", prepost=True, auto_adjust=True)
        if intraday is not None and not intraday.empty:
            cols = {str(c).title(): c for c in intraday.columns}
            oc = cols.get("Open")
            hc = cols.get("High")
            cc = cols.get("Close")
            # "Day open" means the regular-session 09:30 ET open, not the
            # first premarket print. Extended-hours highs may still update HWM.
            if oc is not None:
                try:
                    idx = pd.DatetimeIndex(intraday.index)
                    if idx.tz is None:
                        idx = idx.tz_localize("UTC")
                    ny_idx = idx.tz_convert(NY)
                    regular_mask = ((ny_idx.hour > 9) | ((ny_idx.hour == 9) & (ny_idx.minute >= 30))) & (ny_idx.hour < 16)
                    regular = intraday.loc[regular_mask]
                except Exception:
                    regular = pd.DataFrame()
                if regular is not None and not regular.empty:
                    vals = pd.to_numeric(regular[oc], errors="coerce").dropna()
                    if not vals.empty:
                        open_price = _num(vals.iloc[0])
            if hc is not None:
                vals = pd.to_numeric(intraday[hc], errors="coerce").dropna()
                if not vals.empty:
                    high = _num(vals.max())
            if cc is not None:
                vals = pd.to_numeric(intraday[cc], errors="coerce").dropna()
                if not vals.empty:
                    price = _num(vals.iloc[-1])
        if price <= 0:
            try:
                fi = t.fast_info
                for key in ("last_price", "lastPrice"):
                    try:
                        price = _num(fi[key])
                        if price > 0:
                            break
                    except Exception:
                        pass
            except Exception:
                pass
        if open_price <= 0 or high <= 0:
            daily = t.history(period="5d", interval="1d", auto_adjust=True)
            if daily is not None and not daily.empty:
                if open_price <= 0:
                    open_price = _num(daily["Open"].iloc[-1])
                if high <= 0:
                    high = _num(daily["High"].iloc[-1])
                if price <= 0:
                    price = _num(daily["Close"].iloc[-1])
    except Exception as exc:
        source = f"Yahoo error: {type(exc).__name__}"

    out = {
        "ticker": ticker,
        "day_open": round(open_price, 6),
        "day_high": round(max(high, price), 6),
        "price_fallback": round(price, 6),
        "timestamp": timestamp,
        "cached_epoch": time.time(),
        "source": source,
    }
    cache[ticker] = out
    _save(REF_CACHE, cache)
    return out


def update_high_water_mark(
    ticker: str,
    observed_price: float,
    day_high: float = 0.0,
    manual_peak: float | None = None,
    reset: bool = False,
) -> dict:
    ticker = ticker.upper().strip()
    state = _load(STATE, {})
    old = state.get(ticker, {})
    old_peak = 0.0 if reset else _num(old.get("peak_price"))
    candidates = [old_peak, _num(observed_price), _num(day_high)]
    if manual_peak is not None and _num(manual_peak) > 0:
        candidates.append(_num(manual_peak))
    peak = max(candidates)
    row = {
        "ticker": ticker,
        "peak_price": round(peak, 6),
        "updated": datetime.now(NY).isoformat(timespec="seconds"),
    }
    state[ticker] = row
    _save(STATE, state)
    return row


def reset_high_water_mark(ticker: str, current_price: float) -> dict:
    return update_high_water_mark(ticker, current_price, reset=True)


def _account_drawdown_budget(
    account_total: float,
    account_high_water_mark: float,
    max_trailing_drawdown_pct: float,
) -> dict:
    current_equity = max(0.0, float(account_total))
    account_hwm = max(current_equity, float(account_high_water_mark or 0.0))
    dd_pct = max(0.01, float(max_trailing_drawdown_pct))
    budget = account_hwm * dd_pct / 100.0
    used = max(0.0, account_hwm - current_equity)
    remaining = max(0.0, budget - used)
    return {
        "account_total": current_equity,
        "account_hwm": account_hwm,
        "drawdown_budget": budget,
        "current_drawdown": used,
        "remaining_drawdown_budget": remaining,
        "current_drawdown_pct": (used / account_hwm * 100.0) if account_hwm > 0 else 0.0,
        "already_over_drawdown": used > budget + 1e-8,
    }


def calculate_buy_price_drawdown_scenario(
    shares_held: float,
    average_cost: float,
    current_price: float,
    account_total: float,
    account_high_water_mark: float,
    max_trailing_drawdown_pct: float,
    drop_from_entry_pct: float,
) -> dict:
    """
    Standalone buy-price pullback planner.

    It answers two distinct questions:
    1) From the original entry, how many shares could the *account* carry through
       a selected percentage drop without exceeding the total-account DD budget?
    2) Given the account DD already used today/now, how many of the currently
       held shares can remain exposed from the live price down to that level?
    """
    shares = max(0, int(math.floor(float(shares_held))))
    avg = max(0.0, float(average_cost))
    current = max(0.0, float(current_price))
    drop_pct = max(0.0, min(99.0, float(drop_from_entry_pct)))

    acct = _account_drawdown_budget(
        account_total,
        account_high_water_mark,
        max_trailing_drawdown_pct,
    )

    target_price = avg * (1.0 - drop_pct / 100.0) if avg > 0 else 0.0
    entry_loss_per_share = max(0.0, avg - target_price)

    if entry_loss_per_share <= 0:
        max_shares_from_entry = shares
    else:
        max_shares_from_entry = max(
            0,
            int(math.floor(acct["drawdown_budget"] / entry_loss_per_share)),
        )

    risk_from_current = max(0.0, current - target_price)
    level_breached = target_price > 0 and current <= target_price

    if shares <= 0:
        max_shares_keep_now = 0
    elif level_breached:
        max_shares_keep_now = 0
    elif risk_from_current <= 0:
        max_shares_keep_now = shares
    else:
        max_shares_keep_now = min(
            shares,
            max(0, int(math.floor(acct["remaining_drawdown_budget"] / risk_from_current))),
        )

    shares_to_trim_now = max(0, shares - max_shares_keep_now)
    projected_additional_loss = max_shares_keep_now * risk_from_current
    projected_total_account_drawdown = acct["current_drawdown"] + projected_additional_loss
    projected_account_dd_pct = (
        projected_total_account_drawdown / acct["account_hwm"] * 100.0
        if acct["account_hwm"] > 0 else 0.0
    )

    return {
        **{k: round(v, 6) if isinstance(v, float) else v for k, v in acct.items()},
        "shares_held": shares,
        "average_cost": round(avg, 6),
        "current_price": round(current, 6),
        "drop_from_entry_pct": round(drop_pct, 3),
        "target_price": round(target_price, 6),
        "entry_loss_per_share": round(entry_loss_per_share, 6),
        "max_shares_from_entry": int(max_shares_from_entry),
        "risk_from_current_per_share": round(risk_from_current, 6),
        "max_shares_keep_now": int(max_shares_keep_now),
        "shares_to_trim_now": int(shares_to_trim_now),
        "cash_released_if_trimmed": round(shares_to_trim_now * current, 2),
        "projected_additional_loss": round(projected_additional_loss, 2),
        "projected_total_account_drawdown": round(projected_total_account_drawdown, 2),
        "projected_account_dd_pct": round(projected_account_dd_pct, 3),
        "level_breached": bool(level_breached),
    }


def calculate_independent_stop_scenario(
    shares_held: float,
    average_cost: float,
    current_price: float,
    stop_price: float,
    account_total: float,
    account_high_water_mark: float,
    max_trailing_drawdown_pct: float,
    *,
    scenario_name: str = "Scenario",
    stop_source: str = "selected level",
    active: bool = True,
) -> dict:
    """Evaluate one protective-price scenario by itself.

    Unlike ``calculate_trim_plan`` this helper never compares the supplied stop
    with any other pullback rule.  It is intended for UI scenario analysis where
    the user needs to see the KEEP/TRIM result for each slider independently.
    The selected account trailing-drawdown budget remains the common constraint.
    """
    shares = max(0, int(math.floor(float(shares_held))))
    avg = max(0.0, float(average_cost))
    current = max(0.0, float(current_price))
    stop = max(0.0, float(stop_price or 0.0))

    acct = _account_drawdown_budget(
        account_total,
        account_high_water_mark,
        max_trailing_drawdown_pct,
    )

    valid = bool(active and stop > 0 and current > 0)
    stop_breached = bool(valid and current <= stop)
    risk_per_share = max(0.0, current - stop) if valid else 0.0

    if shares <= 0:
        keep = 0
    elif not valid:
        keep = shares
    elif acct["already_over_drawdown"] or stop_breached:
        keep = 0
    elif risk_per_share <= 0:
        keep = shares
    else:
        keep = min(
            shares,
            max(0, int(math.floor(acct["remaining_drawdown_budget"] / risk_per_share))),
        )

    trim = max(0, shares - keep)
    projected_additional_loss = keep * risk_per_share
    projected_total_drawdown = acct["current_drawdown"] + projected_additional_loss
    projected_drawdown_pct = (
        projected_total_drawdown / acct["account_hwm"] * 100.0
        if acct["account_hwm"] > 0 else 0.0
    )

    if not valid:
        status = "SCENARIO INACTIVE"
        action = "This scenario does not currently produce a usable protective level."
    elif acct["already_over_drawdown"]:
        status = "ACCOUNT TRAILING DRAWDOWN ALREADY EXCEEDED"
        action = "The account is already beyond the selected trailing-drawdown budget."
    elif stop_breached:
        status = "SCENARIO LEVEL ALREADY BREACHED"
        action = "The selected scenario level is at or above the current price, so the condition has already triggered."
    elif trim > 0:
        status = "TRIM REQUIRED FOR THIS SCENARIO"
        action = f"Trim at least {trim:,} share(s) for this scenario so no more than {keep:,} remain exposed."
    else:
        status = "FULL POSITION FITS THIS SCENARIO"
        action = "The current share count fits inside the remaining account drawdown room for this scenario."

    return {
        **{k: round(v, 6) if isinstance(v, float) else v for k, v in acct.items()},
        "scenario_name": str(scenario_name),
        "stop_source": str(stop_source),
        "active": bool(valid),
        "shares_held": int(shares),
        "average_cost": round(avg, 6),
        "current_price": round(current, 6),
        "stop_price": round(stop, 6),
        "risk_per_share": round(risk_per_share, 6),
        "max_shares_allowed_to_remain": int(keep),
        "minimum_shares_to_sell": int(trim),
        "cash_released_by_trim": round(trim * current, 2),
        "projected_additional_loss_at_stop": round(projected_additional_loss, 2),
        "projected_total_drawdown_at_stop": round(projected_total_drawdown, 2),
        "projected_drawdown_pct_at_stop": round(projected_drawdown_pct, 3),
        "stop_breached": bool(stop_breached),
        "status": status,
        "action": action,
    }


def calculate_trim_plan(
    shares_held: float,
    average_cost: float,
    current_price: float,
    day_open: float,
    peak_price: float,
    pullback_from_open_pct: float,
    pullback_from_cost_pct: float,
    pullback_current_to_open_pct: float,
    max_trailing_drawdown_pct: float,
    account_total: float | None = None,
    account_high_water_mark: float | None = None,
) -> dict:
    """
    Account-level trailing-drawdown trim math.

    V28 uses the *whole account* as the drawdown base when account_total is
    supplied. A position can therefore be only 50% of the account while the
    risk budget still reflects the entire account.

    Account budget:
      account HWM × max DD %

    Account DD already used:
      account HWM − current account total/equity

    Remaining shares are then solved from the account DD dollars still
    available and the risk from live price to the selected stock stop.

    For backward compatibility, if account_total is omitted this falls back to
    the older position-HWM budget.
    """
    shares = max(0.0, float(shares_held))
    avg = max(0.0, float(average_cost))
    current = max(0.0, float(current_price))
    open_px = max(0.0, float(day_open))
    peak = max(current, float(peak_price or 0.0))
    open_pb = max(0.0, float(pullback_from_open_pct))
    cost_pb = max(0.0, float(pullback_from_cost_pct))
    current_open_pb = max(0.0, min(100.0, float(pullback_current_to_open_pct)))
    dd_pct = max(0.01, float(max_trailing_drawdown_pct))

    stop_from_open = open_px * (1.0 - open_pb / 100.0) if open_px > 0 else 0.0
    stop_from_cost = avg * (1.0 - cost_pb / 100.0) if avg > 0 else 0.0

    if open_px > 0 and current > open_px:
        current_to_open_move = current - open_px
        stop_from_current_to_open = current - (current_open_pb / 100.0) * current_to_open_move
    else:
        current_to_open_move = 0.0
        stop_from_current_to_open = 0.0

    valid_stops = [x for x in (stop_from_open, stop_from_cost, stop_from_current_to_open) if x > 0]
    protective_stop = max(valid_stops) if valid_stops else 0.0
    stop_source = []
    if abs(protective_stop - stop_from_open) < 1e-8 and stop_from_open > 0:
        stop_source.append("day-open pullback")
    if abs(protective_stop - stop_from_cost) < 1e-8 and stop_from_cost > 0:
        stop_source.append("buy-price pullback")
    if abs(protective_stop - stop_from_current_to_open) < 1e-8 and stop_from_current_to_open > 0:
        stop_source.append("current→open retracement")

    peak_value = shares * peak
    current_value = shares * current

    using_account_model = account_total is not None and float(account_total or 0) > 0
    if using_account_model:
        acct = _account_drawdown_budget(
            float(account_total),
            float(account_high_water_mark or account_total),
            dd_pct,
        )
        drawdown_budget = acct["drawdown_budget"]
        current_drawdown = acct["current_drawdown"]
        remaining_budget = acct["remaining_drawdown_budget"]
        current_drawdown_pct = acct["current_drawdown_pct"]
        already_over_drawdown = acct["already_over_drawdown"]
        account_equity = acct["account_total"]
        account_hwm = acct["account_hwm"]
        budget_basis = "total account HWM"
    else:
        drawdown_budget = peak_value * dd_pct / 100.0
        current_drawdown = max(0.0, peak_value - current_value)
        remaining_budget = max(0.0, drawdown_budget - current_drawdown)
        current_drawdown_pct = current_drawdown / peak_value * 100.0 if peak_value > 0 else 0.0
        already_over_drawdown = current_drawdown > drawdown_budget + 1e-8
        account_equity = current_value
        account_hwm = peak_value
        budget_basis = "position HWM (legacy fallback)"

    def _shares_for_stop(stop_price: float) -> tuple[int, int, float]:
        shares_int = int(math.floor(shares))
        if shares_int <= 0:
            return 0, 0, 0.0
        if stop_price <= 0:
            return shares_int, 0, 0.0
        risk_per_share = max(0.0, current - stop_price)
        if current <= stop_price:
            return 0, shares_int, risk_per_share
        if risk_per_share <= 0:
            return shares_int, 0, risk_per_share
        remain = min(
            shares_int,
            max(0, int(math.floor(remaining_budget / risk_per_share))),
        )
        return remain, max(0, shares_int - remain), risk_per_share

    retrace_max_remain, retrace_min_sell, retrace_risk_per_share = _shares_for_stop(stop_from_current_to_open)
    buy_max_remain, buy_min_sell, buy_risk_per_share = _shares_for_stop(stop_from_cost)

    buy_loss_per_share_from_entry = max(0.0, avg - stop_from_cost)
    if buy_loss_per_share_from_entry <= 0:
        buy_max_shares_from_entry = int(math.floor(shares))
    else:
        buy_max_shares_from_entry = max(
            0,
            int(math.floor(drawdown_budget / buy_loss_per_share_from_entry)),
        )

    if shares > 0 and avg > 0:
        max_entry_drop_pct_for_current_shares = min(
            100.0,
            (drawdown_budget / (shares * avg)) * 100.0,
        )
    else:
        max_entry_drop_pct_for_current_shares = 0.0

    stop_breached = protective_stop > 0 and current <= protective_stop
    additional_risk_per_share = max(0.0, current - protective_stop) if protective_stop > 0 else 0.0

    if shares <= 0:
        max_remain = 0
    elif already_over_drawdown or stop_breached:
        max_remain = 0
    elif protective_stop <= 0 or additional_risk_per_share <= 0:
        max_remain = int(math.floor(shares))
    else:
        max_remain = min(
            int(math.floor(shares)),
            max(0, int(math.floor(remaining_budget / additional_risk_per_share))),
        )

    shares_int = int(math.floor(shares))
    min_sell = max(0, shares_int - max_remain)
    projected_additional_loss = max_remain * additional_risk_per_share
    projected_total_drawdown = current_drawdown + projected_additional_loss
    projected_drawdown_pct = (
        projected_total_drawdown / account_hwm * 100.0
        if account_hwm > 0 else 0.0
    )

    position_allocation_pct = (
        current_value / account_equity * 100.0
        if account_equity > 0 else 0.0
    )

    if already_over_drawdown:
        status = "ACCOUNT TRAILING DRAWDOWN ALREADY EXCEEDED"
        action = "The total account is already beyond the selected trailing-drawdown budget. Trimming this stock can reduce future risk but cannot undo drawdown already incurred."
    elif stop_breached:
        status = "PROTECTIVE STOP LEVEL ALREADY BREACHED"
        action = "The calculated stock protective level is at/above the current price; the planned stop condition has already been reached."
    elif min_sell > 0:
        status = "TRIM REQUIRED"
        action = f"Sell at least {min_sell:,} share(s) now so no more than {max_remain:,} remain exposed while the total account stays inside the selected DD budget."
    else:
        status = "WITHIN ACCOUNT DRAWDOWN BUDGET"
        action = "The full current share count fits inside the total-account trailing-drawdown budget at the calculated stock stop."

    return {
        "shares_held": shares_int,
        "average_cost": round(avg, 6),
        "current_price": round(current, 6),
        "day_open": round(open_px, 6),
        "peak_price": round(peak, 6),
        "current_position_value": round(current_value, 2),
        "peak_position_value": round(peak_value, 2),
        "position_allocation_pct": round(position_allocation_pct, 3),
        "unrealized_pnl": round((current - avg) * shares, 2),

        "account_model_enabled": bool(using_account_model),
        "account_total": round(account_equity, 2),
        "account_high_water_mark": round(account_hwm, 2),
        "budget_basis": budget_basis,

        "stop_from_open": round(stop_from_open, 6),
        "stop_from_cost": round(stop_from_cost, 6),

        "buy_price_drop_pct": round(cost_pb, 3),
        "buy_price_loss_per_share_from_entry": round(buy_loss_per_share_from_entry, 6),
        "buy_price_max_shares_from_entry": int(buy_max_shares_from_entry),
        "max_entry_drop_pct_for_current_shares": round(max_entry_drop_pct_for_current_shares, 3),
        "buy_price_risk_from_current_per_share": round(buy_risk_per_share, 6),
        "buy_price_max_shares_allowed_to_remain": int(buy_max_remain),
        "buy_price_minimum_shares_to_sell": int(buy_min_sell),

        "current_to_open_move": round(current_to_open_move, 6),
        "pullback_current_to_open_pct": round(current_open_pb, 3),
        "stop_from_current_to_open": round(stop_from_current_to_open, 6),
        "current_to_open_risk_per_share": round(retrace_risk_per_share, 6),
        "current_to_open_max_shares_allowed_to_remain": int(retrace_max_remain),
        "current_to_open_minimum_shares_to_sell": int(retrace_min_sell),

        "protective_stop": round(protective_stop, 6),
        "stop_source": " + ".join(stop_source) if stop_source else "not available",
        "max_trailing_drawdown_pct": round(dd_pct, 3),
        "drawdown_budget": round(drawdown_budget, 2),
        "current_drawdown": round(current_drawdown, 2),
        "remaining_drawdown_budget": round(remaining_budget, 2),
        "current_drawdown_pct": round(current_drawdown_pct, 3),
        "additional_risk_per_share": round(additional_risk_per_share, 6),
        "max_shares_allowed_to_remain": int(max_remain),
        "minimum_shares_to_sell": int(min_sell),
        "projected_additional_loss_at_stop": round(projected_additional_loss, 2),
        "projected_total_drawdown_at_stop": round(projected_total_drawdown, 2),
        "projected_drawdown_pct_at_stop": round(projected_drawdown_pct, 3),
        "cash_released_by_trim": round(min_sell * current, 2),
        "remaining_position_value": round(max_remain * current, 2),
        "already_over_drawdown": bool(already_over_drawdown),
        "stop_breached": bool(stop_breached),
        "status": status,
        "action": action,
        "formula_note": (
            "Account DD budget = account HWM × selected DD%. Account DD already used = account HWM − current account total/equity. "
            "Remaining DD budget = account DD budget − account DD already used. "
            "Allowed remaining shares = remaining account DD budget ÷ (current stock price − protective stop). "
            "For buy-price planning: selected level = average entry × (1 − drop%). "
            "Max shares from original entry = full account DD budget ÷ loss/share from entry to that level."
        ),
    }
