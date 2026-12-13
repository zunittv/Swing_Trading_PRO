
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import math

import numpy as np
import pandas as pd
import market_data as yf

NY = ZoneInfo("America/New_York")


def _flat(df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        l0 = set(map(str, out.columns.get_level_values(0)))
        l1 = set(map(str, out.columns.get_level_values(1))) if out.columns.nlevels > 1 else set()
        try:
            if ticker in l0:
                out = out[ticker]
            elif ticker in l1:
                out = out.xs(ticker, axis=1, level=1, drop_level=True)
        except Exception:
            return pd.DataFrame()
    out.columns = [str(c).title() for c in out.columns]
    needed = {"Open", "High", "Low", "Close", "Volume"}
    if not needed.issubset(out.columns):
        return pd.DataFrame()
    return out[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])


def _download_daily(ticker: str) -> pd.DataFrame:
    df = yf.download(
        ticker, period="2y", interval="1d", auto_adjust=True,
        progress=False, threads=False, prepost=False
    )
    return _flat(df, ticker)


def _download_hourly(ticker: str) -> pd.DataFrame:
    end = datetime.now(NY)
    start = end - timedelta(days=58)
    try:
        df = yf.download(
            ticker, start=start, end=end, interval="1h", auto_adjust=True,
            progress=False, threads=False, prepost=True
        )
    except Exception:
        df = pd.DataFrame()
    if df is None or df.empty:
        df = yf.download(
            ticker, period="1mo", interval="1h", auto_adjust=True,
            progress=False, threads=False, prepost=True
        )
    return _flat(df, ticker)


def _live_price(ticker: str, daily: pd.DataFrame, hourly: pd.DataFrame) -> float:
    try:
        fi = yf.Ticker(ticker).fast_info
        for key in ("last_price", "lastPrice"):
            try:
                value = float(fi[key])
                if value > 0 and np.isfinite(value):
                    return value
            except Exception:
                pass
    except Exception:
        pass
    if hourly is not None and not hourly.empty:
        return float(hourly["Close"].iloc[-1])
    if daily is not None and not daily.empty:
        return float(daily["Close"].iloc[-1])
    return 0.0


def _ema(series: pd.Series, span: int) -> pd.Series:
    return series.astype(float).ewm(span=span, adjust=False).mean()


def _atr(frame: pd.DataFrame, length: int = 14) -> pd.Series:
    high = frame["High"].astype(float)
    low = frame["Low"].astype(float)
    close = frame["Close"].astype(float)
    prev = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev).abs(),
        (low - prev).abs(),
    ], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / length, adjust=False).mean()


def _rsi(series: pd.Series, length: int = 14) -> pd.Series:
    delta = series.astype(float).diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / length, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / length, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50.0)


def _macd(series: pd.Series):
    close = series.astype(float)
    line = _ema(close, 12) - _ema(close, 26)
    signal = _ema(line, 9)
    hist = line - signal
    return line, signal, hist


def _pivot_points(frame: pd.DataFrame, left: int, right: int, source: str, weight: float) -> list[dict]:
    if frame is None or len(frame) < left + right + 3:
        return []
    highs = frame["High"].astype(float).to_numpy()
    lows = frame["Low"].astype(float).to_numpy()
    idx = frame.index
    points = []
    n = len(frame)
    for i in range(left, n - right):
        lo_slice = lows[i-left:i+right+1]
        hi_slice = highs[i-left:i+right+1]
        if lows[i] <= np.nanmin(lo_slice):
            recency = 1.0 + 1.5 * (i / max(1, n - 1))
            points.append({
                "price": float(lows[i]),
                "kind": "support",
                "source": source,
                "weight": weight * recency,
                "timestamp": str(idx[i]),
            })
        if highs[i] >= np.nanmax(hi_slice):
            recency = 1.0 + 1.5 * (i / max(1, n - 1))
            points.append({
                "price": float(highs[i]),
                "kind": "resistance",
                "source": source,
                "weight": weight * recency,
                "timestamp": str(idx[i]),
            })
    return points


def _cluster_levels(points: list[dict], tolerance: float) -> list[dict]:
    if not points:
        return []
    pts = sorted(points, key=lambda x: x["price"])
    clusters = []
    for p in pts:
        placed = False
        for c in clusters:
            if abs(p["price"] - c["price"]) <= tolerance:
                total_w = c["weight"] + p["weight"]
                c["price"] = (c["price"] * c["weight"] + p["price"] * p["weight"]) / total_w
                c["weight"] = total_w
                c["touches"] += 1
                c["sources"].add(p["source"])
                c["kinds"].append(p["kind"])
                placed = True
                break
        if not placed:
            clusters.append({
                "price": p["price"],
                "weight": p["weight"],
                "touches": 1,
                "sources": {p["source"]},
                "kinds": [p["kind"]],
            })
    for c in clusters:
        c["sources"] = sorted(c["sources"])
        c["kind"] = (
            "support" if c["kinds"].count("support") >= c["kinds"].count("resistance")
            else "resistance"
        )
        del c["kinds"]
    return clusters


def _key_levels(daily: pd.DataFrame, hourly: pd.DataFrame, price: float, atr: float) -> tuple[list[dict], list[dict], list[dict]]:
    points = []

    # Daily pivots carry the most structural weight.
    points += _pivot_points(daily.tail(180), 3, 3, "Daily pivot", 2.5)
    # Hourly pivots refine the actual entry zone.
    points += _pivot_points(hourly.tail(320), 4, 4, "1H pivot", 1.0)

    close = daily["Close"].astype(float)
    for span, weight in ((20, 1.5), (50, 1.7), (200, 2.0)):
        if len(close) >= span:
            value = float(_ema(close, span).iloc[-1])
            points.append({
                "price": value,
                "kind": "support" if value <= price else "resistance",
                "source": f"EMA{span}",
                "weight": weight,
                "timestamp": "current",
            })

    # Major range boundaries add context.
    for bars, weight in ((20, 1.8), (50, 2.0), (120, 2.2)):
        if len(daily) >= bars:
            window = daily.tail(bars)
            points.append({
                "price": float(window["Low"].min()), "kind": "support",
                "source": f"{bars}D low", "weight": weight, "timestamp": "range"
            })
            points.append({
                "price": float(window["High"].max()), "kind": "resistance",
                "source": f"{bars}D high", "weight": weight, "timestamp": "range"
            })

    tolerance = max(atr * 0.35, price * 0.004)
    clusters = _cluster_levels(points, tolerance)

    # Give a slight score bonus to closer levels, while retaining touch/weight importance.
    for c in clusters:
        distance_atr = abs(c["price"] - price) / max(atr, 1e-8)
        c["distance_atr"] = distance_atr
        c["score"] = c["weight"] + c["touches"] * 0.5 + max(0.0, 2.5 - distance_atr * 0.25)

    supports = [
        c for c in clusters
        if c["price"] < price - max(price * 0.001, atr * 0.03)
    ]
    resistances = [
        c for c in clusters
        if c["price"] > price + max(price * 0.001, atr * 0.03)
    ]
    supports.sort(key=lambda c: c["price"], reverse=True)
    resistances.sort(key=lambda c: c["price"])

    return supports, resistances, clusters


def _level_dict(level: dict | None):
    if not level:
        return None
    return {
        "price": round(float(level["price"]), 4),
        "score": round(float(level.get("score", 0)), 2),
        "touches": int(level.get("touches", 0)),
        "sources": list(level.get("sources", [])),
        "distance_atr": round(float(level.get("distance_atr", 0)), 2),
    }


def _rr(target: float, entry: float, stop: float) -> float:
    risk = entry - stop
    if risk <= 0 or target <= entry:
        return 0.0
    return (target - entry) / risk


def _max_entry_for_rr(target: float, stop: float, desired_rr: float) -> float:
    # desired_rr = (target-entry)/(entry-stop)
    # entry = (target + desired_rr*stop)/(desired_rr+1)
    return (target + desired_rr * stop) / (desired_rr + 1.0)



def calculate_position_size(
    account_total: float,
    risk_pct: float,
    entry: float,
    stop: float,
    max_capital_pct: float = 100.0,
) -> dict:
    """Pure risk-to-stop sizing calculation using whole shares."""
    account_total = max(0.0, float(account_total))
    risk_pct = max(0.0, float(risk_pct))
    entry = max(0.0, float(entry))
    stop = max(0.0, float(stop))
    max_capital_pct = max(0.0, min(100.0, float(max_capital_pct)))

    risk_budget = account_total * risk_pct / 100.0
    risk_per_share = entry - stop
    if account_total <= 0 or entry <= 0 or risk_per_share <= 0:
        return {
            "risk_budget": risk_budget,
            "risk_per_share": max(0.0, risk_per_share),
            "shares_by_risk": 0,
            "shares_by_capital": 0,
            "shares": 0,
            "position_value": 0.0,
            "actual_risk": 0.0,
            "actual_risk_pct": 0.0,
            "capital_limited": False,
        }

    shares_by_risk = math.floor(risk_budget / risk_per_share)
    capital_limit = account_total * max_capital_pct / 100.0
    shares_by_capital = math.floor(capital_limit / entry)
    shares = max(0, min(shares_by_risk, shares_by_capital))
    position_value = shares * entry
    actual_risk = shares * risk_per_share
    actual_risk_pct = actual_risk / account_total * 100.0 if account_total else 0.0

    return {
        "risk_budget": risk_budget,
        "risk_per_share": risk_per_share,
        "shares_by_risk": shares_by_risk,
        "shares_by_capital": shares_by_capital,
        "shares": shares,
        "position_value": position_value,
        "actual_risk": actual_risk,
        "actual_risk_pct": actual_risk_pct,
        "capital_limited": shares_by_capital < shares_by_risk,
    }


def analyze_trade_risk(
    ticker: str,
    account_total: float,
    risk_pct: float,
    desired_rr: float = 2.0,
    max_capital_pct: float = 100.0,
    stop_buffer_atr: float = 0.35,
    current_price_override: float | None = None,
    current_price_source: str | None = None,
) -> dict:
    ticker = ticker.upper().strip()
    account_total = max(0.0, float(account_total))
    risk_pct = max(0.01, float(risk_pct))
    desired_rr = max(0.5, float(desired_rr))
    max_capital_pct = max(1.0, min(100.0, float(max_capital_pct)))
    stop_buffer_atr = max(0.10, min(1.50, float(stop_buffer_atr)))

    daily = _download_daily(ticker)
    hourly = _download_hourly(ticker)
    if len(daily) < 80:
        raise RuntimeError(f"{ticker}: insufficient daily history ({len(daily)} bars).")
    if len(hourly) < 35:
        raise RuntimeError(f"{ticker}: insufficient 1H history ({len(hourly)} bars).")

    try:
        override_price = float(current_price_override or 0)
    except Exception:
        override_price = 0.0
    price = override_price if override_price > 0 else _live_price(ticker, daily, hourly)
    price_source = str(current_price_source or ("Manual/current-price override" if override_price > 0 else "Risk Manager live market data"))
    if price <= 0:
        raise RuntimeError(f"{ticker}: current price unavailable.")

    close = daily["Close"].astype(float)
    atr_series = _atr(daily, 14)
    atr = float(atr_series.iloc[-1])
    atr = max(atr, price * 0.003)

    ema20 = float(_ema(close, 20).iloc[-1])
    ema50 = float(_ema(close, 50).iloc[-1])
    ema200 = float(_ema(close, 200).iloc[-1]) if len(close) >= 200 else None
    rsi14 = float(_rsi(close, 14).iloc[-1])
    macd, macd_signal, macd_hist = _macd(close)

    supports, resistances, clusters = _key_levels(daily, hourly, price, atr)

    # If no pivot support is available, fall back to nearest valid EMA / recent low.
    if supports:
        support1 = supports[0]
    else:
        fallback = min(price - 0.5 * atr, ema20, ema50)
        support1 = {
            "price": max(0.01, fallback), "score": 0, "touches": 1,
            "sources": ["Fallback EMA/ATR"], "distance_atr": abs(price - fallback) / atr
        }

    support_price = float(support1["price"])

    # If a second strong support is very close, place the structural stop below both.
    stop_anchor = support_price
    if len(supports) >= 2:
        s2 = float(supports[1]["price"])
        if support_price - s2 <= 0.80 * atr:
            stop_anchor = s2

    stop = max(0.01, stop_anchor - stop_buffer_atr * atr)

    # Preferred pullback zone sits just above structural support.
    entry_low = max(stop + 0.05 * atr, support_price + 0.05 * atr)
    entry_high = support_price + 0.40 * atr
    if entry_high <= entry_low:
        entry_high = entry_low + 0.20 * atr

    resistance_levels = [float(x["price"]) for x in resistances[:5]]
    if not resistance_levels:
        resistance_levels = [price + 2 * atr, price + 4 * atr]

    # Use the first mapped resistance for the "is this entry good?" test.
    first_resistance = resistance_levels[0]

    # A desired-R:R entry ceiling tells the user how high they can pay before
    # the nearest structural resistance no longer offers enough reward.
    rr_entry_ceiling = _max_entry_for_rr(first_resistance, stop, desired_rr)
    ideal_entry_high = min(entry_high, rr_entry_ceiling)
    ideal_entry_low = entry_low

    nearest_resistance_rr_possible = ideal_entry_high >= ideal_entry_low
    if nearest_resistance_rr_possible:
        preferred_entry = (ideal_entry_low + ideal_entry_high) / 2.0
        entry_status = (
            f"Preferred pullback entry ${ideal_entry_low:.2f}–${ideal_entry_high:.2f} "
            f"keeps roughly {desired_rr:.1f}R available to first resistance."
        )
    else:
        # The first resistance is too close; use the technical zone and label
        # that the trade needs a higher structural target or a lower entry.
        preferred_entry = (entry_low + entry_high) / 2.0
        entry_status = (
            f"Nearest resistance is too close for {desired_rr:.1f}R inside the normal support entry zone. "
            f"For {desired_rr:.1f}R to first resistance, wait for entry ≤ ${rr_entry_ceiling:.2f}, "
            "or require a confirmed breakout to a higher resistance target."
        )

    sizing = calculate_position_size(
        account_total=account_total,
        risk_pct=risk_pct,
        entry=preferred_entry,
        stop=stop,
        max_capital_pct=max_capital_pct,
    )
    risk_per_share = max(0.01, float(sizing["risk_per_share"]))
    risk_budget = float(sizing["risk_budget"])
    shares_by_risk = int(sizing["shares_by_risk"])
    shares_by_capital = int(sizing["shares_by_capital"])
    shares = int(sizing["shares"])
    position_value = float(sizing["position_value"])
    actual_risk = float(sizing["actual_risk"])
    actual_risk_pct = float(sizing["actual_risk_pct"])

    # Structural target ladder.
    target_rows = []
    for res in resistance_levels[:4]:
        if res > preferred_entry:
            target_rows.append({
                "type": "Mapped resistance",
                "price": res,
                "rr": _rr(res, preferred_entry, stop),
            })

    # Add exact R-multiple targets for planning.
    for multiple in (1.0, desired_rr, 3.0):
        target_rows.append({
            "type": f"{multiple:g}R target",
            "price": preferred_entry + multiple * risk_per_share,
            "rr": multiple,
        })

    # Deduplicate close targets.
    target_rows.sort(key=lambda x: x["price"])
    dedup = []
    for row in target_rows:
        if row["price"] <= preferred_entry:
            continue
        if dedup and abs(row["price"] - dedup[-1]["price"]) <= 0.12 * atr:
            # Keep mapped structural level over a synthetic R target.
            if row["type"] == "Mapped resistance":
                dedup[-1] = row
            continue
        dedup.append(row)

    # First mapped resistance and first mapped resistance >= desired R.
    rr_first_resistance = _rr(first_resistance, preferred_entry, stop)
    structural_target = None
    for res in resistance_levels:
        if _rr(res, preferred_entry, stop) >= desired_rr:
            structural_target = res
            break

    desired_rr_target = preferred_entry + desired_rr * risk_per_share
    if structural_target is not None:
        recommended_exit = structural_target
        recommended_exit_note = (
            f"First mapped resistance offering at least {desired_rr:.1f}R."
        )
    else:
        recommended_exit = desired_rr_target
        recommended_exit_note = (
            f"No mapped resistance in the scanned range offers {desired_rr:.1f}R. "
            "This target requires price to clear nearer resistance first."
        )

    rr_recommended = _rr(recommended_exit, preferred_entry, stop)

    # Current-price R:R shows whether the user is chasing versus the proposed zone.
    current_risk = price - stop
    current_rr_first = (
        (first_resistance - price) / current_risk
        if current_risk > 0 and first_resistance > price else 0.0
    )

    if price < stop:
        setup_status = "INVALIDATED — CURRENT PRICE BELOW STRUCTURAL STOP"
    elif entry_low <= price <= entry_high:
        setup_status = "CURRENT PRICE IS IN THE TECHNICAL ENTRY ZONE"
    elif price > entry_high:
        setup_status = "CURRENT PRICE IS ABOVE THE PREFERRED ENTRY ZONE"
    else:
        setup_status = "CURRENT PRICE IS BELOW ENTRY ZONE — WAIT FOR REVERSAL CONFIRMATION"

    if rr_first_resistance >= desired_rr:
        quality = "FAVORABLE STRUCTURAL R:R"
    elif rr_first_resistance >= 1.25:
        quality = "MARGINAL — FIRST RESISTANCE REDUCES R:R"
    else:
        quality = "UNFAVORABLE — WAIT FOR BETTER ENTRY OR BREAKOUT"

    # Technical context, not part of share calculation.
    trend_notes = []
    if price > ema20:
        trend_notes.append("price above EMA20")
    else:
        trend_notes.append("price below EMA20")
    if price > ema50:
        trend_notes.append("price above EMA50")
    else:
        trend_notes.append("price below EMA50")
    if ema200 is not None:
        trend_notes.append("above EMA200" if price > ema200 else "below EMA200")
    if float(macd_hist.iloc[-1]) > 0:
        trend_notes.append("Daily MACD histogram positive")
    else:
        trend_notes.append("Daily MACD histogram negative")
    if rsi14 >= 70:
        trend_notes.append("RSI14 extended")
    elif rsi14 <= 40:
        trend_notes.append("RSI14 weak/reset")
    else:
        trend_notes.append("RSI14 neutral/constructive")

    cap_limited = bool(sizing["capital_limited"])
    sizing_note = (
        f"Risk budget supports {shares_by_risk} shares, but available-capital limit supports "
        f"{shares_by_capital}; position is capital-capped."
        if cap_limited
        else f"Position is sized from ${risk_budget:,.2f} maximum loss divided by ${risk_per_share:.2f} risk/share."
    )

    # Chart data.
    chart_daily = daily.tail(130).copy()
    chart_daily["EMA20"] = _ema(daily["Close"].astype(float), 20).tail(len(chart_daily)).to_numpy()
    chart_daily["EMA50"] = _ema(daily["Close"].astype(float), 50).tail(len(chart_daily)).to_numpy()
    chart_daily_rows = []
    for idx, row in chart_daily.iterrows():
        try:
            date_label = pd.Timestamp(idx).strftime("%Y-%m-%d")
        except Exception:
            date_label = str(idx)
        chart_daily_rows.append({
            "date": date_label,
            "timestamp": pd.Timestamp(idx).isoformat(),
            "Open": float(row["Open"]), "High": float(row["High"]), "Low": float(row["Low"]),
            "Volume": float(row["Volume"]) if np.isfinite(row["Volume"]) else None,
            "Close": float(row["Close"]),
            "EMA20": round(float(row["EMA20"]), 4),
            "EMA50": round(float(row["EMA50"]), 4),
            "Entry": round(float(preferred_entry), 4),
            "Stop": round(float(stop), 4),
            "Resistance1": round(float(first_resistance), 4),
            "RecommendedExit": round(float(recommended_exit), 4),
        })

    chart_hourly = hourly.tail(180).copy()
    chart_hourly_rows = []
    for idx, row in chart_hourly.iterrows():
        try:
            time_label = pd.Timestamp(idx).strftime("%m-%d %H:%M")
        except Exception:
            time_label = str(idx)
        chart_hourly_rows.append({
            "time": time_label,
            "timestamp": pd.Timestamp(idx).isoformat(),
            "Open": float(row["Open"]), "High": float(row["High"]), "Low": float(row["Low"]),
            "Volume": float(row["Volume"]) if np.isfinite(row["Volume"]) else None,
            "Close": float(row["Close"]),
            "EntryLow": round(float(ideal_entry_low), 4),
            "EntryHigh": round(float(ideal_entry_high if nearest_resistance_rr_possible else entry_high), 4),
            "Stop": round(float(stop), 4),
            "Resistance1": round(float(first_resistance), 4),
        })

    return {
        "ticker": ticker,
        "current_price_source": price_source,
        "current_price_override_used": bool(override_price > 0),
        "timestamp": datetime.now(NY).isoformat(timespec="seconds"),
        "price": round(price, 4),
        "account_total": round(account_total, 2),
        "risk_pct": round(risk_pct, 3),
        "risk_budget": round(risk_budget, 2),
        "desired_rr": round(desired_rr, 2),
        "max_capital_pct": round(max_capital_pct, 2),

        "shares": int(shares),
        "shares_by_risk": int(shares_by_risk),
        "shares_by_capital": int(shares_by_capital),
        "position_value": round(position_value, 2),
        "position_pct_account": round(position_value / account_total * 100.0, 2) if account_total else 0.0,
        "risk_per_share": round(risk_per_share, 4),
        "actual_risk": round(actual_risk, 2),
        "actual_risk_pct": round(actual_risk_pct, 3),
        "sizing_note": sizing_note,
        "capital_limited": cap_limited,

        "entry_low": round(ideal_entry_low, 4),
        "entry_high": round(ideal_entry_high if nearest_resistance_rr_possible else entry_high, 4),
        "technical_entry_low": round(entry_low, 4),
        "technical_entry_high": round(entry_high, 4),
        "preferred_entry": round(preferred_entry, 4),
        "rr_entry_ceiling": round(rr_entry_ceiling, 4),
        "entry_status": entry_status,
        "setup_status": setup_status,

        "stop": round(stop, 4),
        "stop_anchor": round(stop_anchor, 4),
        "stop_buffer_atr": round(stop_buffer_atr, 2),

        "first_resistance": round(first_resistance, 4),
        "rr_first_resistance": round(rr_first_resistance, 2),
        "current_rr_first_resistance": round(current_rr_first, 2),
        "recommended_exit": round(recommended_exit, 4),
        "recommended_exit_rr": round(rr_recommended, 2),
        "recommended_exit_note": recommended_exit_note,
        "desired_rr_target": round(desired_rr_target, 4),
        "quality": quality,
        "targets": [
            {"type": x["type"], "price": round(float(x["price"]), 4), "rr": round(float(x["rr"]), 2)}
            for x in dedup[:8]
        ],

        "support_levels": [_level_dict(x) for x in supports[:5]],
        "resistance_levels": [_level_dict(x) for x in resistances[:5]],

        "atr": round(atr, 4),
        "atr_pct": round(atr / price * 100.0, 2),
        "ema20": round(ema20, 4),
        "ema50": round(ema50, 4),
        "ema200": round(ema200, 4) if ema200 is not None else None,
        "rsi14": round(rsi14, 2),
        "macd": round(float(macd.iloc[-1]), 4),
        "macd_signal": round(float(macd_signal.iloc[-1]), 4),
        "macd_hist": round(float(macd_hist.iloc[-1]), 4),
        "technical_context": " · ".join(trend_notes),

        "daily_chart": chart_daily_rows,
        "hourly_chart": chart_hourly_rows,

        "method_note": (
            "Long-swing framework. Position size = account risk dollars ÷ (planned entry − structural stop), "
            "capped by the selected maximum capital allocation. Support/resistance combines recent Daily/1H pivots, "
            "EMA20/50/200 and major 20/50/120-day range boundaries. Stops are placed below structural support with an ATR buffer."
        ),
    }
