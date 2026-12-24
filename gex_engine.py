
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import csv
import json
import logging
import math
import re

import numpy as np
import pandas as pd
import market_data as yf

logger = logging.getLogger(__name__)
NY = ZoneInfo("America/New_York")
BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
HISTORY = DATA / "gex_history.csv"
DATA.mkdir(exist_ok=True)

HISTORY_FIELDS = [
    "timestamp", "ticker", "spot", "net_gex_mm", "call_gex_mm", "put_gex_mm",
    "gross_gex_mm", "net_gex_pct_gross", "regime", "direction",
    "zero_gamma_spot", "call_wall", "put_wall", "options_count", "total_open_interest"
]


def _num(v, default=0.0) -> float:
    try:
        x = float(v)
        return x if np.isfinite(x) else default
    except Exception:
        return default


def _safe_unavailable(ticker: str, reason: str, *, spot: float | None = None, reference_only: bool = False, attempts: list[str] | None = None) -> dict:
    """Return a shape-stable unavailable GEX payload so optional GEX can never crash callers."""
    payload = {
        "ticker": str(ticker or "").upper().strip(),
        "available": False,
        "reason": str(reason or "GEX unavailable"),
        "state": "GEX UNAVAILABLE",
        "regime": "UNAVAILABLE",
        "direction": "UNAVAILABLE",
        "implication": "GEX is unavailable; price/volume analysis should continue without the gamma overlay.",
        "trajectory": "No current GEX trajectory is available.",
        "net_gex_mm": 0.0,
        "call_gex_mm": 0.0,
        "put_gex_mm": 0.0,
        "gross_gex_mm": 0.0,
        "net_gex_pct_gross": 0.0,
        "zero_gamma_spot": None,
        "zero_gamma_distance_pct": None,
        "hedge_balance_spot": None,
        "hedge_balance_distance_pct": None,
        "hedge_balance_profile": [],
        "hedge_balance_meta": {},
        "call_wall": None,
        "put_wall": None,
        "gamma_magnet": None,
        "options_count": 0,
        "total_open_interest": 0,
        "expiration_count": 0,
        "expiry_summary": [],
        "strike_profile": [],
        "gex_profile": [],
        "reference_only": bool(reference_only),
        "reference_attempts": list(attempts or []),
        "method_note": "GEX is optional. When unavailable, no gamma adjustment should be applied to the core price/volume model.",
        "assumptions": [],
    }
    try:
        if spot is not None and float(spot) > 0:
            payload["spot"] = round(float(spot), 4)
    except Exception:
        pass
    return payload


def _spot(ticker: str) -> float:
    t = yf.Ticker(ticker)
    try:
        fi = t.fast_info
        for key in ("last_price", "lastPrice"):
            try:
                v = _num(fi[key])
                if v > 0:
                    return v
            except Exception:
                pass
    except Exception:
        pass

    try:
        h = t.history(period="5d", interval="1d", auto_adjust=True)
        if h is not None and not h.empty:
            return _num(h["Close"].dropna().iloc[-1])
    except Exception:
        pass
    return 0.0


def _expiry_dt(expiry: str) -> datetime | None:
    try:
        d = pd.Timestamp(expiry).date()
        from opening_lab.history import close_time
        return close_time(d)
    except Exception:
        return None


def _gamma_bs(spot: np.ndarray | float, strike, t_years, iv, rate: float):
    """
    Black-Scholes gamma. Same gamma formula for calls and puts.
    Dividend yield is intentionally ignored for this naive model.
    """
    s = np.asarray(spot, dtype=float)
    k = np.asarray(strike, dtype=float)
    t = np.asarray(t_years, dtype=float)
    sigma = np.asarray(iv, dtype=float)

    s = np.maximum(s, 1e-8)
    k = np.maximum(k, 1e-8)
    t = np.maximum(t, 1e-8)
    sigma = np.maximum(sigma, 1e-6)

    d1 = (np.log(s / k) + (rate + 0.5 * sigma * sigma) * t) / (sigma * np.sqrt(t))
    pdf = np.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    return pdf / (s * sigma * np.sqrt(t))


def _delta_bs(spot: np.ndarray | float, strike, t_years, iv, rate: float, is_call):
    """Black-Scholes option delta used by the hedge-balance estimator."""
    ss = np.asarray(spot, dtype=float)
    k = np.asarray(strike, dtype=float)
    t = np.asarray(t_years, dtype=float)
    sigma = np.asarray(iv, dtype=float)
    calls = np.asarray(is_call, dtype=bool)

    ss = np.maximum(ss, 1e-8)
    k = np.maximum(k, 1e-8)
    t = np.maximum(t, 1e-8)
    sigma = np.maximum(sigma, 1e-6)
    d1 = (np.log(ss / k) + (rate + 0.5 * sigma * sigma) * t) / (sigma * np.sqrt(t))
    # NumPy does not expose erf in every supported build, so vectorize math.erf.
    erf = np.vectorize(math.erf, otypes=[float])
    nd1 = 0.5 * (1.0 + erf(d1 / math.sqrt(2.0)))
    call_delta = nd1
    put_delta = nd1 - 1.0
    return np.where(calls, call_delta, put_delta)


def _dealer_hedge_balance_level(contracts: dict, spot: float, rate: float):
    """
    Estimate the stock price where call- and put-driven dealer stock hedges offset.

    Assumption for this *separate* diagnostic: public OI is treated as customer-long
    options and dealers are the opposing short-option side. The stock hedge needed by
    the dealer is therefore +customer option delta * OI * 100 shares. Calls contribute
    positive stock hedge inventory, puts negative stock hedge inventory. The balance
    level is where the two are equal and net stock hedge inventory is near zero.

    This is deliberately distinct from zero-gamma: zero-gamma is about the sign of
    marginal gamma/hedging response, while this is a delta-hedge inventory balance.
    """
    if not contracts or spot <= 0:
        return None, [], {}

    strikes = np.asarray(contracts.get("strike", []), dtype=float)
    t = np.asarray(contracts.get("t", []), dtype=float)
    iv = np.asarray(contracts.get("iv", []), dtype=float)
    oi = np.asarray(contracts.get("oi", []), dtype=float)
    is_call = np.asarray(contracts.get("is_call", []), dtype=bool)
    if not (len(strikes) and len(strikes) == len(t) == len(iv) == len(oi) == len(is_call)):
        return None, [], {}
    if not bool(np.any(is_call)) or not bool(np.any(~is_call)):
        return None, [], {"reason": "both call and put open interest are required"}

    def hedge_at(s: float):
        delta = _delta_bs(float(s), strikes, t, iv, rate, is_call)
        gamma = _gamma_bs(float(s), strikes, t, iv, rate)
        shares = delta * oi * 100.0
        # Under the baseline customer-long assumption, d(required dealer stock hedge)/dS
        # equals customer option gamma * OI * 100 shares.  These call/put components
        # are stored separately so the UI can flip either side when a different
        # dealer-positioning assumption is selected.
        flow_per_dollar = gamma * oi * 100.0
        call_shares = float(np.nansum(shares[is_call]))
        put_shares = float(np.nansum(shares[~is_call]))
        call_flow = float(np.nansum(flow_per_dollar[is_call]))
        put_flow = float(np.nansum(flow_per_dollar[~is_call]))
        net_shares = call_shares + put_shares
        gross_shares = abs(call_shares) + abs(put_shares)
        return net_shares, call_shares, put_shares, gross_shares, call_flow, put_flow

    min_k = float(np.nanmin(strikes))
    max_k = float(np.nanmax(strikes))
    lo = max(0.01, min(spot * 0.65, min_k * 0.90))
    hi = max(spot * 1.35, max_k * 1.10)
    if hi <= lo:
        hi = max(lo * 1.5, spot * 1.35)
    grid = np.linspace(lo, hi, 181)
    vals = []
    call_vals = []
    put_vals = []
    gross_vals = []
    call_flow_vals = []
    put_flow_vals = []
    for px in grid:
        net_s, call_s, put_s, gross_s, call_f, put_f = hedge_at(float(px))
        vals.append(net_s)
        call_vals.append(call_s)
        put_vals.append(put_s)
        gross_vals.append(gross_s)
        call_flow_vals.append(call_f)
        put_flow_vals.append(put_f)

    crossings = []
    for i in range(1, len(grid)):
        y0, y1 = vals[i - 1], vals[i]
        if y0 == 0:
            crossings.append(float(grid[i - 1]))
        elif y0 * y1 < 0:
            x0, x1 = float(grid[i - 1]), float(grid[i])
            frac = abs(y0) / max(abs(y0) + abs(y1), 1e-12)
            crossings.append(x0 + frac * (x1 - x0))

    true_crossing = bool(crossings)
    if crossings:
        balance = min(crossings, key=lambda x: abs(x - spot))
    else:
        idx = int(np.nanargmin(np.abs(np.asarray(vals, dtype=float))))
        balance = float(grid[idx])

    b_net, b_call, b_put, b_gross, b_call_flow, b_put_flow = hedge_at(balance)
    cur_net, cur_call, cur_put, cur_gross, cur_call_flow, cur_put_flow = hedge_at(float(spot))
    eps = max(float(spot) * 0.0025, 0.01)
    up_net = hedge_at(float(spot) + eps)[0]
    dn_net = hedge_at(max(0.01, float(spot) - eps))[0]
    sensitivity = (up_net - dn_net) / max(2.0 * eps, 1e-9)

    sparse = []
    for i in range(0, len(grid), 4):
        sparse.append({
            "spot": round(float(grid[i]), 4),
            "net_hedge_shares_mm": round(float(vals[i]) / 1e6, 4),
            "call_hedge_shares_mm": round(float(call_vals[i]) / 1e6, 4),
            "put_hedge_shares_mm": round(float(put_vals[i]) / 1e6, 4),
            "call_hedge_flow_shares_per_dollar_mm": round(float(call_flow_vals[i]) / 1e6, 6),
            "put_hedge_flow_shares_per_dollar_mm": round(float(put_flow_vals[i]) / 1e6, 6),
            "net_hedge_flow_shares_per_dollar_mm": round(float(call_flow_vals[i] + put_flow_vals[i]) / 1e6, 6),
        })

    residual_pct = abs(b_net) / b_gross * 100.0 if b_gross > 0 else None
    meta = {
        "true_crossing": true_crossing,
        "current_net_hedge_shares_mm": round(cur_net / 1e6, 4),
        "current_call_hedge_shares_mm": round(cur_call / 1e6, 4),
        "current_put_hedge_shares_mm": round(cur_put / 1e6, 4),
        "current_gross_hedge_shares_mm": round(cur_gross / 1e6, 4),
        "balance_net_hedge_shares_mm": round(b_net / 1e6, 4),
        "balance_call_hedge_shares_mm": round(b_call / 1e6, 4),
        "balance_put_hedge_shares_mm": round(b_put / 1e6, 4),
        "balance_residual_pct": None if residual_pct is None else round(residual_pct, 3),
        "hedge_sensitivity_shares_per_dollar_mm": round(sensitivity / 1e6, 4),
        "current_call_hedge_flow_shares_per_dollar_mm": round(cur_call_flow / 1e6, 6),
        "current_put_hedge_flow_shares_per_dollar_mm": round(cur_put_flow / 1e6, 6),
        "current_net_hedge_flow_shares_per_dollar_mm": round((cur_call_flow + cur_put_flow) / 1e6, 6),
        "balance_call_hedge_flow_shares_per_dollar_mm": round(b_call_flow / 1e6, 6),
        "balance_put_hedge_flow_shares_per_dollar_mm": round(b_put_flow / 1e6, 6),
    }
    return round(float(balance), 4), sparse, meta


def _load_recent(ticker: str, limit: int = 5) -> list[dict]:
    if not HISTORY.exists():
        return []
    rows = []
    try:
        with HISTORY.open("r", newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if str(row.get("ticker", "")).upper() == ticker.upper():
                    rows.append(row)
    except Exception:
        return []
    return rows[-limit:]


def record_gex_snapshot(result: dict):
    if not result or not result.get("available") or result.get("volatility_estimated"):
        return
    row = {k: result.get(k, "") for k in HISTORY_FIELDS}
    exists = HISTORY.exists()
    with HISTORY.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=HISTORY_FIELDS)
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def _direction_from_history(ticker: str, net_gex_mm: float, gross_gex_mm: float, config: dict, estimated=False):
    hist = [] if estimated else _load_recent(ticker, limit=4)
    threshold_pct = float(config.get("gex_direction_threshold_pct_gross", 1.0))
    threshold_mm = max(0.01, abs(gross_gex_mm) * threshold_pct / 100.0)

    prev_net = None
    trend_reference = None
    if hist:
        prev_net = _num(hist[-1].get("net_gex_mm"), None)
    if len(hist) >= 3:
        trend_reference = _num(hist[-3].get("net_gex_mm"), None)
    elif hist:
        trend_reference = _num(hist[0].get("net_gex_mm"), None)

    delta_prev = None if prev_net is None else net_gex_mm - prev_net
    delta_trend = None if trend_reference is None else net_gex_mm - trend_reference
    driver = delta_trend if delta_trend is not None else delta_prev

    if driver is None:
        direction = "BUILDING BASELINE"
    elif driver > threshold_mm:
        direction = "MORE POSITIVE"
    elif driver < -threshold_mm:
        direction = "MORE NEGATIVE"
    else:
        direction = "STABLE"

    return {
        "direction": direction,
        "previous_net_gex_mm": None if prev_net is None else round(prev_net, 3),
        "change_vs_previous_mm": None if delta_prev is None else round(delta_prev, 3),
        "trend_change_mm": None if delta_trend is None else round(delta_trend, 3),
        "history_samples": len(hist),
        "direction_threshold_mm": round(threshold_mm, 3),
    }


def _zero_gamma_level(contracts: dict, spot: float, rate: float):
    if not contracts or spot <= 0:
        return None, []

    strikes = contracts["strike"]
    t = contracts["t"]
    iv = contracts["iv"]
    oi = contracts["oi"]
    signs = contracts["sign"]

    lo = max(0.01, spot * 0.72)
    hi = spot * 1.28
    grid = np.linspace(lo, hi, 101)
    values = []

    for s in grid:
        gamma = _gamma_bs(float(s), strikes, t, iv, rate)
        gex = gamma * oi * 100.0 * (float(s) ** 2) * 0.01 * signs
        values.append(float(np.nansum(gex)) / 1e6)

    crossings = []
    for i in range(1, len(grid)):
        y0, y1 = values[i - 1], values[i]
        if y0 == 0:
            crossings.append(float(grid[i - 1]))
        elif y0 * y1 < 0:
            x0, x1 = float(grid[i - 1]), float(grid[i])
            # Linear interpolation between grid points.
            frac = abs(y0) / (abs(y0) + abs(y1))
            crossings.append(x0 + frac * (x1 - x0))

    if not crossings:
        return None, [{"spot": round(float(s), 4), "net_gex_mm": round(float(v), 3)} for s, v in zip(grid[::5], values[::5])]

    nearest = min(crossings, key=lambda x: abs(x - spot))
    sparse = [{"spot": round(float(s), 4), "net_gex_mm": round(float(v), 3)} for s, v in zip(grid[::5], values[::5])]
    return round(float(nearest), 4), sparse


def _analyze_naive_gex_direct(ticker: str, config: dict | None = None, spot_override: float | None = None, spot_source: str | None = None,
                              *, modeled=None) -> dict:
    config = config or {}
    ticker = ticker.upper().strip()

    if not config.get("enable_naive_gex", True):
        return {"ticker": ticker, "available": False, "reason": "disabled"}

    try:
        override_spot = float(spot_override or 0)
    except Exception:
        override_spot = 0.0
    spot = override_spot if override_spot > 0 else _spot(ticker)
    if not math.isfinite(spot) or spot <= 0:
        return {"ticker": ticker, "available": False, "reason": "spot unavailable"}

    failure = "no_expiries"
    if modeled is None:
        try:
            tkr = yf.Ticker(ticker)
            expiries = list(tkr.options or [])
        except Exception:
            expiries = []
            failure = "expiry_lookup_failed"
    else:
        expiries = sorted(modeled)

    if not expiries:
        return {
            "ticker": ticker,
            "available": False,
            "reason": "no listed option expirations returned",
            "chain_issue": failure,
            "spot": round(spot, 4),
        }

    from opening_lab import history as h
    now = h.now_et()
    max_dte = int(config.get("gex_max_dte", 60))
    max_exp = int(config.get("gex_max_expirations", 6))
    strike_range = float(config.get("gex_strike_range_pct", 35.0)) / 100.0
    min_oi = max(0, int(config.get("gex_min_open_interest", 1)))
    rate = float(config.get("gex_risk_free_rate", 0.04))

    usable_exp = []
    for expiry in expiries:
        exp_dt = _expiry_dt(expiry)
        if exp_dt is None or not h.trading(exp_dt.date()):
            continue
        dte = (exp_dt - now).total_seconds() / 86400.0
        if dte <= 0:
            continue
        if dte <= max_dte:
            usable_exp.append((expiry, exp_dt, max(0.03, dte)))
    usable_exp.sort(key=lambda x: x[1])
    usable_exp = usable_exp[:max_exp]

    if not usable_exp:
        return {
            "ticker": ticker,
            "available": False,
            "reason": f"no expirations inside {max_dte} DTE",
            "spot": round(spot, 4),
        }

    failure = "unusable_rows"
    rows = []
    expiry_summary = []

    low_strike = spot * (1.0 - strike_range)
    high_strike = spot * (1.0 + strike_range)

    for expiry, exp_dt, dte in usable_exp:
        if modeled is None:
            try:
                chain = tkr.option_chain(expiry)
                calls, puts = chain.calls, chain.puts
            except Exception as exc:
                failure = "chain_request_failed"
                if (type(exc).__name__ == "YFRateLimitError" or
                        getattr(getattr(exc, "response", None), "status_code", None) == 429):
                    break
                continue
        else:
            calls, puts = modeled[expiry]

        exp_call = 0.0
        exp_put = 0.0
        exp_oi = 0
        exp_count = 0

        for side, frame, sign in (("CALL", calls, 1.0), ("PUT", puts, -1.0)):
            if frame is None or frame.empty:
                continue
            for _, r in frame.iterrows():
                strike = _num(r.get("strike"))
                oi = int(max(0, _num(r.get("openInterest"))))
                iv = _num(r.get("historicalVolatility" if modeled is not None else "impliedVolatility"))
                if strike <= 0 or oi < min_oi or iv <= 0.00001:
                    continue
                if strike < low_strike or strike > high_strike:
                    continue
                # Remove clearly broken IV rows while leaving high-volatility names usable.
                if iv > 6.0:
                    continue

                t_years = max((exp_dt - now).total_seconds(), 3600.0) / (365.0 * 86400.0)
                gamma = float(_gamma_bs(spot, strike, t_years, iv, rate))
                if not np.isfinite(gamma) or gamma <= 0:
                    continue

                # Dollar gamma exposure per 1% move in the underlying:
                # gamma * OI * 100 shares * S^2 * 1%.
                raw_gex = gamma * oi * 100.0 * (spot ** 2) * 0.01
                signed_gex = raw_gex * sign

                rows.append({
                    "expiry": expiry,
                    "dte": round(dte, 2),
                    "side": side,
                    "strike": strike,
                    "oi": oi,
                    "iv": iv,
                    "gamma": gamma,
                    "gex": signed_gex,
                    "standard": str(r.get("contractSize", "REGULAR")).upper() == "REGULAR",
                })
                exp_count += 1
                exp_oi += oi
                if sign > 0:
                    exp_call += raw_gex
                else:
                    exp_put -= raw_gex

        if exp_count:
            expiry_summary.append({
                "expiry": expiry,
                "dte": round(dte, 1),
                "call_gex_mm": round(exp_call / 1e6, 3),
                "put_gex_mm": round(exp_put / 1e6, 3),
                "net_gex_mm": round((exp_call + exp_put) / 1e6, 3),
                "open_interest": int(exp_oi),
                "contracts_counted": int(exp_count),
            })

    if {r["side"] for r in rows if r["oi"] > 0} != {"CALL", "PUT"}:
        return {
            "ticker": ticker,
            "available": False,
            "chain_issue": failure,
            "reason": "no usable option rows after filters",
            "spot": round(spot, 4),
        }

    call_gex = sum(r["gex"] for r in rows if r["side"] == "CALL")
    put_gex = sum(r["gex"] for r in rows if r["side"] == "PUT")
    net_gex = call_gex + put_gex
    gross_gex = abs(call_gex) + abs(put_gex)

    net_mm = net_gex / 1e6
    call_mm = call_gex / 1e6
    put_mm = put_gex / 1e6
    gross_mm = gross_gex / 1e6
    net_pct_gross = (net_gex / gross_gex * 100.0) if gross_gex > 0 else 0.0

    neutral_threshold = float(config.get("gex_neutral_threshold_pct_gross", 5.0))
    if net_pct_gross > neutral_threshold:
        regime = "POSITIVE GEX"
        implication = "Naively stabilizing / mean-reverting: dealer hedging would tend to sell strength and buy weakness."
    elif net_pct_gross < -neutral_threshold:
        regime = "NEGATIVE GEX"
        implication = "Naively amplifying / trend-sensitive: dealer hedging would tend to buy strength and sell weakness."
    else:
        regime = "NEAR-NEUTRAL GEX"
        implication = "Transition / balanced gamma: neither stabilizing nor amplifying assumption clearly dominates."

    by_strike = {}
    for r in rows:
        k = round(float(r["strike"]), 4)
        bucket = by_strike.setdefault(k, {"strike": k, "call_gex": 0.0, "put_gex": 0.0, "net_gex": 0.0, "oi": 0})
        bucket["net_gex"] += r["gex"]
        bucket["oi"] += int(r["oi"])
        if r["side"] == "CALL":
            bucket["call_gex"] += r["gex"]
        else:
            bucket["put_gex"] += r["gex"]

    strike_rows = []
    for k in sorted(by_strike):
        b = by_strike[k]
        strike_rows.append({
            "strike": k,
            "call_gex_mm": round(b["call_gex"] / 1e6, 3),
            "put_gex_mm": round(b["put_gex"] / 1e6, 3),
            "net_gex_mm": round(b["net_gex"] / 1e6, 3),
            "open_interest": int(b["oi"]),
        })

    # Select levels before rounding to millions, which can hide small exposures.
    call_wall = max(by_strike, key=lambda k: by_strike[k]["call_gex"])
    put_wall = min(by_strike, key=lambda k: by_strike[k]["put_gex"])
    magnet = max(by_strike, key=lambda k: abs(by_strike[k]["net_gex"]))
    if not by_strike[magnet]["net_gex"]:
        magnet = None

    contracts = {
        "strike": np.array([r["strike"] for r in rows], dtype=float),
        "t": np.array([
            max((_expiry_dt(r["expiry"]) - now).total_seconds(), 3600.0) / (365.0 * 86400.0)
            for r in rows
        ], dtype=float),
        "iv": np.array([r["iv"] for r in rows], dtype=float),
        "oi": np.array([r["oi"] for r in rows], dtype=float),
        "sign": np.array([1.0 if r["side"] == "CALL" else -1.0 for r in rows], dtype=float),
        "is_call": np.array([r["side"] == "CALL" for r in rows], dtype=bool),
    }
    zero_gamma, gex_profile = _zero_gamma_level(contracts, spot, rate)
    hedge_balance, hedge_balance_profile, hedge_balance_meta = _dealer_hedge_balance_level(contracts, spot, rate)

    trend = _direction_from_history(ticker, net_mm, gross_mm, config, modeled is not None)
    direction = trend["direction"]

    if modeled is not None:
        trajectory = "Estimated IV. No comparison with listed-IV history."
    elif regime == "POSITIVE GEX" and direction == "MORE POSITIVE":
        trajectory = "Stabilizing/pinning pressure is strengthening under the naive model."
    elif regime == "POSITIVE GEX" and direction == "MORE NEGATIVE":
        trajectory = "Still positive, but the stabilizing gamma cushion is weakening."
    elif regime == "NEGATIVE GEX" and direction == "MORE NEGATIVE":
        trajectory = "Negative-gamma amplification risk is increasing."
    elif regime == "NEGATIVE GEX" and direction == "MORE POSITIVE":
        trajectory = "Still negative, but the gamma regime is improving toward neutral/positive."
    elif regime == "NEAR-NEUTRAL GEX" and direction == "MORE POSITIVE":
        trajectory = "Gamma is near a transition and moving toward positive."
    elif regime == "NEAR-NEUTRAL GEX" and direction == "MORE NEGATIVE":
        trajectory = "Gamma is near a transition and moving toward negative."
    else:
        trajectory = "Gamma regime is broadly stable versus recent snapshots."

    total_oi = sum(int(r["oi"]) for r in rows)
    result = {
        "ticker": ticker,
        "available": True,
        "spot_source": str(spot_source or ("Manual/current-price override" if override_spot > 0 else "GEX spot market data")),
        "spot_override_used": bool(override_spot > 0),
        "timestamp": now.isoformat(timespec="seconds"),
        "spot": round(spot, 4),
        "regime": regime,
        "direction": direction,
        "state": f"{regime} · {direction}",
        "implication": implication,
        "trajectory": trajectory,
        "net_gex_mm": round(net_mm, 3),
        "call_gex_mm": round(call_mm, 3),
        "put_gex_mm": round(put_mm, 3),
        "gross_gex_mm": round(gross_mm, 3),
        "net_gex_pct_gross": round(net_pct_gross, 2),
        "previous_net_gex_mm": trend["previous_net_gex_mm"],
        "change_vs_previous_mm": trend["change_vs_previous_mm"],
        "trend_change_mm": trend["trend_change_mm"],
        "history_samples": trend["history_samples"],
        "direction_threshold_mm": trend["direction_threshold_mm"],
        "zero_gamma_spot": zero_gamma,
        "zero_gamma_distance_pct": (
            round((zero_gamma / spot - 1.0) * 100.0, 2) if zero_gamma is not None and spot > 0 else None
        ),
        "hedge_balance_spot": hedge_balance,
        "hedge_balance_distance_pct": (
            round((hedge_balance / spot - 1.0) * 100.0, 2) if hedge_balance is not None and spot > 0 else None
        ),
        "hedge_balance_profile": hedge_balance_profile,
        "hedge_balance_meta": hedge_balance_meta,
        "call_wall": call_wall,
        "put_wall": put_wall,
        "gamma_magnet": magnet,
        "options_count": len(rows),
        "total_open_interest": int(total_oi),
        "expiration_count": len(expiry_summary),
        "expiry_summary": expiry_summary,
        "strike_profile": strike_rows,
        # Retain only pricing inputs for the next-session what-if. Never roll an
        # expired strike into Monday just because it dominated the aggregate.
        "opening_rate": rate,
        "opening_chain": [[r["expiry"], r["side"], r["strike"], r["oi"], r["iv"]]
                          for r in rows if r["standard"] and r["oi"] > 0] if config.get("opening_map") else [],
        "gex_profile": gex_profile,
        "assumptions": [
            "Calls are assigned positive GEX and puts negative GEX for the separate naive GEX regime model.",
            "Dealer Hedge Balance uses a different explicit assumption: public call/put OI is treated as customer-long and dealers as the opposing short-option side; call and put delta hedges can then offset in stock-share terms.",
            "Open interest does not reveal who is long or short. The hedge-balance line is therefore an estimated inventory-equilibrium reference, not observed dealer flow.",
            "Gamma uses a single historical volatility estimate across strikes. No listed IV or option quotes."
            if modeled is not None else "Black-Scholes gamma is estimated from Yahoo implied volatility with zero dividend yield and a configurable flat risk-free rate.",
            "Standard 100-share contract multiplier is assumed; adjusted option contracts can differ.",
            "Open interest updates more slowly than live prices, so intraday GEX changes partly reflect spot/IV movement rather than new positioning.",
        ],
        "method_note": "Naive GEX is a positioning/volatility-regime estimate, not a bullish/bearish price forecast.",
    }
    return result



def _translate_reference_level(level, xau_spot: float, ref_spot: float, mode: str):
    if level is None:
        return None
    try:
        value = float(level)
        if not np.isfinite(value) or value <= 0 or xau_spot <= 0 or ref_spot <= 0:
            return None
        if mode == "additive_basis":
            # Gold futures and spot are both quoted in USD/oz. Preserve the live
            # futures/spot basis when translating a futures option strike to spot.
            return value - (ref_spot - xau_spot)
        # ETF/options proxy: preserve percentage distance from the reference spot.
        return xau_spot * (value / ref_spot)
    except Exception:
        return None


def _translate_reference_profile(rows: list[dict] | None, xau_spot: float, ref_spot: float, mode: str, key: str) -> list[dict]:
    out = []
    for row in rows or []:
        item = dict(row)
        raw = item.get(key)
        translated = _translate_reference_level(raw, xau_spot, ref_spot, mode)
        item[f"reference_{key}"] = raw
        item[key] = None if translated is None else round(float(translated), 4)
        out.append(item)
    return out


def _gold_reference_candidates(config: dict) -> list[str]:
    choice = str(config.get("xau_gex_reference_source", "Auto: GC options then GLD proxy") or "").strip().lower()
    if "gld" in choice and "auto" not in choice and "gc" not in choice:
        return ["GLD"]
    if "gc" in choice and "auto" not in choice and "gld" not in choice:
        return ["GC=F"]
    return ["GC=F", "GLD", "IAU"]


def analyze_xauusd_options_reference(config: dict | None = None, spot_override: float | None = None, spot_source: str | None = None) -> dict:
    """
    Build an options-positioning reference for XAUUSD without pretending spot gold
    has a native centralized listed-options chain.

    Preference order is configurable. GC=F is the desired COMEX/futures reference.
    Because Yahoo/yfinance does not consistently expose futures-option chains, an
    optional GLD options proxy can be used as a clearly-labelled fallback.
    Strike/wall levels are translated back to XAUUSD-equivalent prices.
    """
    config = config or {}
    try:
        xau_spot = float(spot_override or 0)
    except Exception:
        xau_spot = 0.0
    if xau_spot <= 0:
        xau_spot = _spot("XAUUSD")
    if xau_spot <= 0:
        return {"ticker": "XAUUSD", "available": False, "reason": "XAUUSD spot unavailable"}

    attempts = []
    for ref_symbol in _gold_reference_candidates(config):
        try:
            ref_spot = _spot(ref_symbol)
            if ref_spot <= 0:
                attempts.append(f"{ref_symbol}: reference price unavailable")
                continue
            ref = _analyze_naive_gex_direct(
                ref_symbol, config, spot_override=ref_spot,
                spot_source=(
                    "Yahoo GC=F futures reference" if ref_symbol == "GC=F"
                    else f"Yahoo {ref_symbol} gold ETF options reference"
                ),
            )
        except Exception:
            attempts.append(f"{ref_symbol}: reference feed unavailable")
            continue
        if not ref.get("available"):
            attempts.append(f"{ref_symbol}: {ref.get('reason', 'options unavailable')}")
            continue

        mode = "additive_basis" if ref_symbol == "GC=F" else "ratio"
        result = dict(ref)
        raw_levels = {
            "call_wall": ref.get("call_wall"),
            "put_wall": ref.get("put_wall"),
            "gamma_magnet": ref.get("gamma_magnet"),
            "zero_gamma_spot": ref.get("zero_gamma_spot"),
            "hedge_balance_spot": ref.get("hedge_balance_spot"),
        }
        for key, raw in raw_levels.items():
            result[f"reference_{key}"] = raw
            translated = _translate_reference_level(raw, xau_spot, ref_spot, mode)
            result[key] = None if translated is None else round(float(translated), 4)

        result["strike_profile"] = _translate_reference_profile(ref.get("strike_profile"), xau_spot, ref_spot, mode, "strike")
        result["gex_profile"] = _translate_reference_profile(ref.get("gex_profile"), xau_spot, ref_spot, mode, "spot")
        result["hedge_balance_profile"] = _translate_reference_profile(ref.get("hedge_balance_profile"), xau_spot, ref_spot, mode, "spot")
        result.update({
            "ticker": "XAUUSD",
            "spot": round(float(xau_spot), 4),
            "spot_source": str(spot_source or "XAUUSD spot market data"),
            "reference_only": True,
            "reference_symbol": ref_symbol,
            "reference_spot": round(float(ref_spot), 4),
            "reference_market": (
                "COMEX Gold futures-options reference" if ref_symbol == "GC=F"
                else f"{ref_symbol} gold ETF options proxy fallback"
            ),
            "reference_quality": "preferred" if ref_symbol == "GC=F" else "fallback",
            "translation_method": (
                "live additive futures/spot basis" if ref_symbol == "GC=F"
                else "percentage-distance translation from GLD to XAUUSD"
            ),
            "basis": round(float(ref_spot - xau_spot), 4) if ref_symbol == "GC=F" else None,
            "basis_pct": round(float((ref_spot / xau_spot - 1.0) * 100.0), 4) if ref_symbol == "GC=F" and xau_spot > 0 else None,
            "reference_attempts": attempts,
        })
        zg = result.get("zero_gamma_spot")
        result["zero_gamma_distance_pct"] = (
            round((float(zg) / xau_spot - 1.0) * 100.0, 2) if zg is not None and xau_spot > 0 else None
        )
        hb = result.get("hedge_balance_spot")
        result["hedge_balance_distance_pct"] = (
            round((float(hb) / xau_spot - 1.0) * 100.0, 2) if hb is not None and xau_spot > 0 else None
        )
        if ref_symbol == "GC=F":
            note = (
                "XAUUSD has no centralized listed option chain. GEX and option walls come from the GC futures-options reference; "
                "strike-derived levels are shifted by the current GC futures minus XAUUSD spot basis and are reference-only."
            )
        else:
            note = (
                "XAUUSD has no centralized listed option chain. Higher-priority gold-options references were unavailable through the configured feed, so this snapshot uses "
                f"{ref_symbol} listed options as a fallback proxy. Strike-derived levels are translated by percentage distance and are reference-only."
            )
        result.update(chain_source="Yahoo Finance options", volatility_estimated=False,
                      chain_as_of=datetime.now(NY).isoformat(timespec="seconds"), oi_date=None)
        result["method_note"] = note
        result["assumptions"] = list(ref.get("assumptions", [])) + [note]
        return result

    return _safe_unavailable(
        "XAUUSD",
        "No usable gold options reference chain was returned. " + ("; ".join(attempts) if attempts else "No reference sources were available."),
        spot=xau_spot, reference_only=True, attempts=attempts,
    )


def _daily_gex(symbol, config, spot, source):
    """Reuse Opening Lab validation and split-aware returns, never its forecast cache."""
    from opening_lab import history as h, occ
    now = h.now_et()
    today = now.date()
    target = today if h.trading(today) and now < h.close_time(today) else h.adjacent(today, 1)
    report = occ.series(symbol)
    raw = h._chart(symbol, True)
    dates = {datetime.fromtimestamp(ts, h.ET).date(): {} for ts in raw["timestamp"]}
    days, splits = h.attach_daily(symbol, dates, set(), raw, now)
    end = max(d for d, slots in days.items() if slots.get(-1, {}).get("close"))
    # Allow one session for publication delay, with the actual cutoff shown.
    expected = h.adjacent(target)
    if end < h.adjacent(expected) or end > expected:
        return {}
    snapshot = occ.make_chain(symbol, report, days, splits, target,
                              {"day": end.isoformat(), "close": spot})
    if not snapshot:
        return {}
    groups = {}
    for expiry, side, strike, interest, hv in snapshot["opening_chain"]:
        pair = groups.setdefault(expiry, ([], []))
        pair[0 if side == "CALL" else 1].append(
            dict(strike=strike, openInterest=interest, historicalVolatility=hv))
    frames = {exp: (pd.DataFrame(c), pd.DataFrame(p)) for exp, (c, p) in groups.items()}
    data = _analyze_naive_gex_direct(symbol, config, spot, source, modeled=frames)
    if not data.get("available"):
        return {}
    data.update(chain_source="OCC daily open interest", chain_as_of=snapshot["timestamp"],
                oi_date=None, volatility_estimated=True, volatility_through=end.isoformat(),
                history_lagged=end < expected, **snapshot["occ"])
    return data


def analyze_naive_gex(ticker: str, config: dict | None = None, spot_override: float | None = None,
                      spot_source: str | None = None) -> dict:
    """Use one complete source per calculation. Opening maps own their as-of rules."""
    config = config or {}
    ticker = str(ticker or "").upper().strip()
    spot = _num(spot_override)
    if not config.get("enable_naive_gex", True):
        return _safe_unavailable(ticker, "disabled", spot=spot)
    try:
        if yf.is_spot_gold(ticker) or ticker in {"XAUUSD", "XAU/USD", "XAU-USD"}:
            return analyze_xauusd_options_reference(config, spot_override, spot_source)
        result = _analyze_naive_gex_direct(ticker, config, spot_override, spot_source)
        if result.get("available"):
            from opening_lab.history import now_et
            result.update(chain_source="Yahoo Finance options", volatility_estimated=False,
                          chain_as_of=now_et().isoformat(timespec="seconds"), oi_date=None)
            return result
        spot = spot if spot > 0 else _num(result.get("spot"))
    except Exception:
        result = _safe_unavailable(ticker, "Listed options unavailable.", spot=spot)
    if config.get("opening_map") or not config.get("daily_wall_fallback"):
        return result
    if spot <= 0:
        return _safe_unavailable(ticker, "No usable spot. Check the ticker or supply a manual price.")
    if (not re.fullmatch(r"[A-Z]{1,7}(?:-[A-Z])?", ticker)
            or yf.is_crypto_symbol(ticker) or yf.is_spot_gold(ticker)):
        return _safe_unavailable(ticker, "No eligible listed chain for this instrument.", spot=spot)
    issue = result.get("chain_issue", "listed_unavailable")
    try:
        fallback = _daily_gex(ticker, config, spot, spot_source)
        if fallback.get("available"):
            fallback["chain_issue"] = issue
            logger.info("Options primary=%s fallback=occ", issue)
            return fallback
    except Exception:
        # Never log provider bodies, URLs, symbols, spot or account data.
        pass
    logger.warning("Options primary=%s fallback=unavailable", issue)
    return _safe_unavailable(ticker, "Listed options and the OCC estimate are unavailable. Retry later.",
                             spot=spot)
