from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo
import math
from time import time

import numpy as np
import pandas as pd
import market_data as yf
try:
    from premium_market_data import massive_configured, massive_recent_stock_flow, massive_gc_volume_confirmation
except Exception:
    def massive_configured(*args, **kwargs): return False
    def massive_recent_stock_flow(*args, **kwargs): return {"available": False}
    def massive_gc_volume_confirmation(*args, **kwargs): return {"available": False}

NY = ZoneInfo("America/New_York")

STACK_TIMEFRAMES = ["1m", "2m", "10m", "15m", "1h", "4h"]
STACK_TF_SCOPE = {"1m":"MINOR","2m":"MINOR","10m":"MAJOR","15m":"MAJOR","1h":"MAJOR","4h":"MAJOR"}
STACK_TF_WEIGHT = {"1m":0.75,"2m":0.90,"10m":1.25,"15m":1.50,"1h":1.85,"4h":2.40}
_STACK_FRAME_CACHE: dict[str, tuple[float, pd.DataFrame, pd.DataFrame]] = {}


def _num(v, default=0.0) -> float:
    try:
        x = float(v)
        return x if np.isfinite(x) else default
    except Exception:
        return default


def _flat(df: pd.DataFrame | None, ticker: str = "") -> pd.DataFrame:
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
    needed = {}
    for canon in ("Open", "High", "Low", "Close", "Volume"):
        src = rename.get(canon.lower())
        if src is not None:
            needed[src] = canon
    x = x.rename(columns=needed)
    cols = [c for c in ("Open", "High", "Low", "Close", "Volume") if c in x.columns]
    x = x[cols].copy()
    for c in cols:
        x[c] = pd.to_numeric(x[c], errors="coerce")
    if all(c in x.columns for c in ("High", "Low", "Close", "Volume")):
        x = x.dropna(subset=["High", "Low", "Close", "Volume"])
    return x


def _download_frames(ticker: str, interval: str, lookback_sessions: int):
    # Yahoo intraday history is limited. 15m/30m is sufficient for recent positioning zones.
    period = "1mo" if interval in ("5m", "15m", "30m") else "3mo"
    intraday = yf.download(
        ticker, period=period, interval=interval, prepost=True,
        auto_adjust=True, progress=False, threads=False,
    )
    intraday = _flat(intraday, ticker)
    daily = yf.download(
        ticker, period="6mo", interval="1d", auto_adjust=True,
        progress=False, threads=False,
    )
    daily = _flat(daily, ticker)

    if not intraday.empty and isinstance(intraday.index, pd.DatetimeIndex):
        idx = intraday.index
        try:
            if idx.tz is None:
                idx = idx.tz_localize("UTC").tz_convert(NY)
            else:
                idx = idx.tz_convert(NY)
            intraday.index = idx
        except Exception:
            pass
        dates = pd.Series(intraday.index.date, index=intraday.index)
        unique = list(dict.fromkeys(dates.tolist()))
        if lookback_sessions > 0 and len(unique) > lookback_sessions:
            keep = set(unique[-lookback_sessions:])
            intraday = intraday[[d in keep for d in intraday.index.date]].copy()
    return intraday, daily


def _daily_atr(daily: pd.DataFrame, fallback_price: float) -> float:
    if daily is None or daily.empty or len(daily) < 5:
        return max(fallback_price * 0.025, 0.01)
    h = daily["High"].astype(float)
    l = daily["Low"].astype(float)
    c = daily["Close"].astype(float)
    pc = c.shift(1)
    tr = pd.concat([(h-l).abs(), (h-pc).abs(), (l-pc).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/14, adjust=False).mean().iloc[-1]
    return max(_num(atr, fallback_price * 0.025), fallback_price * 0.002)


def _rsi(series: pd.Series, n: int = 14) -> float:
    if series is None or len(series) < n + 2:
        return 50.0
    d = series.diff()
    up = d.clip(lower=0).ewm(alpha=1/n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1/n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    out = 100 - (100 / (1 + rs))
    return _num(out.iloc[-1], 50.0)


def _technical_context(daily: pd.DataFrame, spot: float) -> dict:
    if daily is None or daily.empty:
        return {"score": 0.0, "ema20": None, "ema50": None, "rsi14": None, "trend": "UNKNOWN"}
    c = daily["Close"].astype(float)
    ema20 = _num(c.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = _num(c.ewm(span=50, adjust=False).mean().iloc[-1]) if len(c) >= 20 else ema20
    rsi14 = _rsi(c, 14)
    score = 0.0
    score += 15 if spot >= ema20 else -15
    score += 12 if ema20 >= ema50 else -12
    if 52 <= rsi14 <= 70:
        score += 8
    elif 30 <= rsi14 < 48:
        score -= 6
    elif rsi14 > 78:
        score -= 5
    trend = "UP" if score >= 15 else "DOWN" if score <= -15 else "MIXED"
    return {
        "score": round(score, 2), "ema20": round(ema20, 4), "ema50": round(ema50, 4),
        "rsi14": round(rsi14, 2), "trend": trend,
    }


def _estimate_buy_share(row, prev_close: float) -> float:
    h, l, c, o = map(_num, (row.get("High"), row.get("Low"), row.get("Close"), row.get("Open")))
    rng = max(h - l, 1e-9)
    close_location = np.clip((c - l) / rng, 0.0, 1.0)
    direction = 1.0 if c > prev_close else -1.0 if c < prev_close else 0.0
    body_direction = 1.0 if c > o else -1.0 if c < o else 0.0
    # Heuristic aggressive-flow proxy, not true bid/ask classification.
    share = 0.50 + 0.28 * (2.0 * close_location - 1.0) + 0.14 * direction + 0.08 * body_direction
    return float(np.clip(share, 0.08, 0.92))


def _build_profile(frame: pd.DataFrame, spot: float, bins: int, half_life_days: float):
    if frame is None or frame.empty or len(frame) < 10:
        return [], None, 0.0, 0.0
    lows = frame["Low"].astype(float)
    highs = frame["High"].astype(float)
    lo = float(lows.quantile(0.005))
    hi = float(highs.quantile(0.995))
    if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
        lo, hi = float(lows.min()), float(highs.max())
    if hi <= lo:
        lo, hi = spot * 0.95, spot * 1.05
    edges = np.linspace(lo, hi, max(12, int(bins)) + 1)
    n = len(edges) - 1
    raw_buy = np.zeros(n); raw_sell = np.zeros(n); weighted_buy = np.zeros(n); weighted_sell = np.zeros(n)
    now = frame.index.max() if isinstance(frame.index, pd.DatetimeIndex) else None
    prev_close = _num(frame["Close"].iloc[0], spot)

    for idx, row in frame.iterrows():
        low, high, vol = _num(row.get("Low")), _num(row.get("High")), max(0.0, _num(row.get("Volume")))
        close = _num(row.get("Close"), prev_close)
        if vol <= 0 or high < low:
            prev_close = close; continue
        if high == low:
            high = low + max(spot * 1e-6, 1e-6)
        buy_share = _estimate_buy_share(row, prev_close)
        sell_share = 1.0 - buy_share
        age_days = 0.0
        if now is not None:
            try:
                age_days = max(0.0, (now - idx).total_seconds() / 86400.0)
            except Exception:
                age_days = 0.0
        decay = 0.5 ** (age_days / max(0.25, half_life_days))
        span = high - low
        start = max(0, np.searchsorted(edges, low, side="right") - 1)
        end = min(n - 1, np.searchsorted(edges, high, side="left"))
        allocated = 0.0
        overlaps = []
        for i in range(start, end + 1):
            ov = max(0.0, min(high, edges[i+1]) - max(low, edges[i]))
            if ov > 0:
                overlaps.append((i, ov)); allocated += ov
        if not overlaps:
            mid = (low + high) / 2.0
            i = int(np.clip(np.searchsorted(edges, mid) - 1, 0, n-1))
            overlaps = [(i, 1.0)]; allocated = 1.0
        for i, ov in overlaps:
            frac = ov / allocated
            v = vol * frac
            raw_buy[i] += v * buy_share; raw_sell[i] += v * sell_share
            weighted_buy[i] += v * buy_share * decay; weighted_sell[i] += v * sell_share * decay
        prev_close = close

    total_w = weighted_buy + weighted_sell
    total_raw = raw_buy + raw_sell
    max_w = float(total_w.max()) if len(total_w) else 0.0
    rows = []
    for i in range(n):
        tw = float(total_w[i]); buy = float(weighted_buy[i]); sell = float(weighted_sell[i])
        center = float((edges[i] + edges[i+1]) / 2.0)
        imbalance = ((buy - sell) / tw * 100.0) if tw > 0 else 0.0
        rows.append({
            "low": round(float(edges[i]), 4), "high": round(float(edges[i+1]), 4), "center": round(center, 4),
            "raw_volume": int(round(float(total_raw[i]))), "weighted_volume": round(tw, 1),
            "estimated_buy_volume": round(buy, 1), "estimated_sell_volume": round(sell, 1),
            "estimated_buy_pct": round((buy / tw * 100.0) if tw > 0 else 50.0, 1),
            "estimated_sell_pct": round((sell / tw * 100.0) if tw > 0 else 50.0, 1),
            "imbalance_pct": round(imbalance, 1),
            "volume_strength": round((tw / max_w * 100.0) if max_w > 0 else 0.0, 1),
        })
    poc = max(rows, key=lambda r: r["weighted_volume"]) if rows else None
    buy_total = float(weighted_buy.sum()); sell_total = float(weighted_sell.sum())
    balance = ((buy_total - sell_total) / max(buy_total + sell_total, 1.0)) * 100.0
    return rows, poc, buy_total, balance


def _blend_tape_flow_into_profile(profile: list[dict], heuristic_balance: float, ticker: str, config: dict) -> tuple[list[dict], float, dict]:
    """Blend Massive trade-vs-NBBO classification into the recent volume profile.

    Older bars keep the OHLCV proxy. Recent full-tape prints get much more weight
    in directional *imbalance*, while total historical volume/POC remains intact.
    """
    if not profile or not massive_configured() or str(ticker).upper().strip() == "XAUUSD":
        return profile, heuristic_balance, {"available": False, "source": "OHLCV proxy only"}
    lookback = int(config.get("volume_pressure_live_flow_minutes", 45) or 45)
    limit = int(config.get("volume_pressure_live_flow_trade_limit", 12000) or 12000)
    try:
        flow = massive_recent_stock_flow(ticker, lookback_minutes=lookback, limit=limit, cache_seconds=10)
    except Exception as exc:
        return profile, heuristic_balance, {"available": False, "reason": str(exc), "source": "OHLCV proxy only"}
    if not flow.get("available"):
        return profile, heuristic_balance, flow
    trades = flow.get("trades")
    if trades is None or getattr(trades, "empty", True):
        return profile, heuristic_balance, flow
    tape_bins = [{"buy": 0.0, "sell": 0.0} for _ in profile]
    lows = np.array([_num(r.get("low")) for r in profile], dtype=float)
    highs = np.array([_num(r.get("high")) for r in profile], dtype=float)
    for _, tr in trades.iterrows():
        price = _num(tr.get("price")); size = max(0.0, _num(tr.get("size")))
        if price <= 0 or size <= 0: continue
        idxs = np.where((price >= lows) & (price <= highs))[0]
        if len(idxs) == 0:
            continue
        i = int(idxs[0]); side = str(tr.get("side") or "")
        if side == "BUY": tape_bins[i]["buy"] += size
        elif side == "SELL": tape_bins[i]["sell"] += size
    max_bin = max([x["buy"] + x["sell"] for x in tape_bins] + [1.0])
    for row, tb in zip(profile, tape_bins):
        tv = tb["buy"] + tb["sell"]
        row["tape_buy_volume"] = round(tb["buy"], 1)
        row["tape_sell_volume"] = round(tb["sell"], 1)
        row["tape_volume"] = round(tv, 1)
        if tv <= 0:
            continue
        tape_imb = (tb["buy"] - tb["sell"]) / tv * 100.0
        # High-volume tape bins can dominate the heuristic, but never erase it.
        weight = float(np.clip(0.35 + 0.50 * math.sqrt(tv / max_bin), 0.35, 0.85))
        old = _num(row.get("imbalance_pct"))
        blended = (1.0 - weight) * old + weight * tape_imb
        row["ohlcv_imbalance_pct"] = round(old, 1)
        row["tape_imbalance_pct"] = round(tape_imb, 1)
        row["tape_blend_weight_pct"] = round(weight * 100.0, 1)
        row["imbalance_pct"] = round(blended, 1)
        row["estimated_buy_pct"] = round(float(np.clip(50.0 + blended / 2.0, 0.0, 100.0)), 1)
        row["estimated_sell_pct"] = round(100.0 - row["estimated_buy_pct"], 1)
        row["flow_source"] = "Massive SIP trades vs NBBO + OHLCV"
    coverage = float(flow.get("coverage_pct", 0.0)) / 100.0
    global_weight = float(np.clip(0.35 + 0.45 * coverage, 0.35, 0.80))
    tape_balance = _num(flow.get("imbalance_pct"))
    blended_balance = (1.0 - global_weight) * float(heuristic_balance) + global_weight * tape_balance
    flow = dict(flow)
    flow.pop("trades", None)
    flow["blended_weight_pct"] = round(global_weight * 100.0, 1)
    flow["heuristic_balance_pct"] = round(float(heuristic_balance), 1)
    flow["blended_balance_pct"] = round(float(blended_balance), 1)
    return profile, float(blended_balance), flow


def _blend_gc_confirmation(heuristic_balance: float, ticker: str, config: dict) -> tuple[float, dict]:
    """Blend centralized COMEX GC flow into XAUUSD directional pressure only.

    GC and XAUUSD are separate instruments, so GC volume is never mapped onto
    XAUUSD price bins or used as the XAUUSD price. It only confirms/rejects the
    directional volume read.
    """
    raw = str(ticker or "").upper().replace("/", "").replace("_", "").strip()
    if raw != "XAUUSD":
        return float(heuristic_balance), {"available": False, "reason": "GC confirmation is only for XAUUSD"}
    lookback = int(config.get("xau_gc_confirmation_minutes", 15) or 15)
    base_weight = float(config.get("xau_gc_confirmation_weight", 0.28) or 0.28)
    base_weight = float(np.clip(base_weight, 0.0, 0.45))
    # Primary: existing Databento live GC trade store from Gold Trading Automated.
    # Fallback: legacy Massive GC feed; otherwise leave the heuristic untouched.
    try:
        from gold_subscription_bridge import gc_confirmation
        flow = gc_confirmation(window_minutes=lookback)
    except Exception as exc:
        flow = {"available": False, "reason": f"GC shared feed: {type(exc).__name__}"}
    if not flow.get("available") and massive_configured():
        try:
            flow = massive_gc_volume_confirmation(window_minutes=lookback)
        except Exception as exc:
            flow = {"available": False, "reason": f"Massive GC: {type(exc).__name__}"}
    if not flow.get("available"):
        return float(heuristic_balance), flow
    coverage = float(np.clip(_num(flow.get("coverage_pct"), 0.0) / 100.0, 0.0, 1.0))
    # True trade-vs-BBO flow gets the full configured weight; bar-direction
    # fallback is intentionally discounted because direction is inferred.
    class_factor = 1.0 if str(flow.get("classification")) in ("trade-vs-BBO", "aggressor-side") else 0.60
    weight = float(np.clip(base_weight * (0.55 + 0.45 * coverage) * class_factor, 0.0, 0.45))
    gc_balance = float(np.clip(_num(flow.get("imbalance_pct"), 0.0), -100.0, 100.0))
    blended = (1.0 - weight) * float(heuristic_balance) + weight * gc_balance
    out = dict(flow)
    out["xau_spot_balance_before_gc_pct"] = round(float(heuristic_balance), 1)
    out["gc_confirmation_weight_pct"] = round(weight * 100.0, 1)
    out["blended_xau_balance_pct"] = round(float(blended), 1)
    out["agreement"] = (
        "CONFIRMS" if abs(heuristic_balance) >= 3 and np.sign(heuristic_balance) == np.sign(gc_balance)
        else "DIVERGES" if abs(heuristic_balance) >= 3 and abs(gc_balance) >= 8 and np.sign(heuristic_balance) != np.sign(gc_balance)
        else "MIXED"
    )
    return float(blended), out


ZONE_SCHEMA_VERSION = 2


def _zone_strength(row: dict | None, side: str) -> float:
    """Return a stable 0-100 zone strength for both enriched and raw profile rows."""
    row = row or {}
    existing = row.get("strength")
    try:
        existing_f = float(existing)
        if np.isfinite(existing_f):
            return float(np.clip(existing_f, 0.0, 100.0))
    except Exception:
        pass
    volume_strength = float(np.clip(_num(row.get("volume_strength"), 0.0), 0.0, 100.0))
    imbalance = _num(row.get("imbalance_pct"), 0.0)
    directional = max(0.0, imbalance) if str(side).upper() == "DEMAND" else max(0.0, -imbalance)
    return float(np.clip(0.62 * volume_strength + 0.38 * directional, 0.0, 100.0))


def normalize_pressure_zone(row: dict | None, side: str, source: str | None = None) -> dict:
    """Normalize demand/supply rows to one schema regardless of how the zone was selected.

    The old fallback path copied a raw volume-profile row. Raw rows contain
    ``volume_strength`` but not ``strength``. Normal peak-filter zones did add
    ``strength``. That schema mismatch caused intermittent KeyError('strength')
    failures whenever a side needed the fallback path.
    """
    side = "DEMAND" if str(side).upper().startswith("D") else "SUPPLY"
    z = dict(row or {})
    low = _num(z.get("low"), _num(z.get("center"), 0.0))
    high = _num(z.get("high"), low)
    if high < low:
        low, high = high, low
    center = _num(z.get("center"), (low + high) / 2.0)
    z.update({
        "low": round(low, 4),
        "high": round(high, 4),
        "center": round(center, 4),
        "raw_volume": int(round(max(0.0, _num(z.get("raw_volume"), 0.0)))),
        "weighted_volume": round(max(0.0, _num(z.get("weighted_volume"), 0.0)), 1),
        "estimated_buy_volume": round(max(0.0, _num(z.get("estimated_buy_volume"), 0.0)), 1),
        "estimated_sell_volume": round(max(0.0, _num(z.get("estimated_sell_volume"), 0.0)), 1),
        "estimated_buy_pct": round(float(np.clip(_num(z.get("estimated_buy_pct"), 50.0), 0.0, 100.0)), 1),
        "estimated_sell_pct": round(float(np.clip(_num(z.get("estimated_sell_pct"), 50.0), 0.0, 100.0)), 1),
        "imbalance_pct": round(float(np.clip(_num(z.get("imbalance_pct"), 0.0), -100.0, 100.0)), 1),
        "volume_strength": round(float(np.clip(_num(z.get("volume_strength"), 0.0), 0.0, 100.0)), 1),
        "strength": round(_zone_strength(z, side), 1),
        "side": side,
        "zone_source": str(source or z.get("zone_source") or "PROFILE_PEAK"),
        "schema_version": ZONE_SCHEMA_VERSION,
    })
    return z


def normalize_pressure_zones(rows: list[dict] | None, side: str, source: str | None = None) -> list[dict]:
    return [normalize_pressure_zone(r, side, source=source) for r in (rows or [])]


def summarize_zone_context(result: dict | None, spot: float | None = None) -> dict:
    """Compact, schema-safe context for Pattern/Candle Volume consumers."""
    result = result or {}
    px = _num(spot, _num(result.get("spot"), 0.0))
    demand = normalize_pressure_zones(result.get("demand_zones"), "DEMAND")
    supply = normalize_pressure_zones(result.get("supply_zones"), "SUPPLY")
    if px > 0:
        demand = sorted(demand, key=lambda z: abs(px - _num(z.get("center"), px)))
        supply = sorted(supply, key=lambda z: abs(px - _num(z.get("center"), px)))
    dz = demand[0] if demand else None
    sz = supply[0] if supply else None
    ds = _zone_strength(dz, "DEMAND") if dz else 0.0
    ss = _zone_strength(sz, "SUPPLY") if sz else 0.0
    return {
        "available": bool(result.get("available")) and bool(demand or supply),
        "ticker": result.get("ticker"),
        "interval": result.get("interval"),
        "bias": result.get("bias"),
        "pressure_score": _num(result.get("pressure_score"), 0.0),
        "demand_strength": round(ds, 1),
        "supply_strength": round(ss, 1),
        "zone_balance": round(ds - ss, 1),
        "nearest_demand_center": None if not dz else dz.get("center"),
        "nearest_supply_center": None if not sz else sz.get("center"),
        "zone_schema_version": ZONE_SCHEMA_VERSION,
    }


def _peak_rows(profile: list[dict], min_strength: float = 42.0) -> list[dict]:
    out = []
    for i, r in enumerate(profile):
        v = r["weighted_volume"]
        left = profile[i-1]["weighted_volume"] if i else -1
        right = profile[i+1]["weighted_volume"] if i + 1 < len(profile) else -1
        if r["volume_strength"] >= min_strength and v >= left and v >= right:
            out.append(r)
    if not out and profile:
        out = sorted(profile, key=lambda r: r["weighted_volume"], reverse=True)[:5]
    return out


def _zones(profile: list[dict], spot: float):
    peaks = _peak_rows(profile)
    demand, supply = [], []
    for r in peaks:
        demand_zone = normalize_pressure_zone(r, "DEMAND", source="PEAK_FILTER")
        if _num(r.get("center")) <= spot * 1.01 and _num(r.get("imbalance_pct")) >= -5:
            demand.append(demand_zone)
        supply_zone = normalize_pressure_zone(r, "SUPPLY", source="PEAK_FILTER")
        if _num(r.get("center")) >= spot * 0.99 and _num(r.get("imbalance_pct")) <= 5:
            supply.append(supply_zone)

    demand = sorted(demand, key=lambda r: (abs(spot-_num(r.get("center"), spot)), -_zone_strength(r, "DEMAND")))[:4]
    supply = sorted(supply, key=lambda r: (abs(spot-_num(r.get("center"), spot)), -_zone_strength(r, "SUPPLY")))[:4]

    # Always have a structural zone on each side when profile permits. Crucially,
    # fallback rows are normalized too; they are never returned as raw profile rows.
    if not demand:
        below = [normalize_pressure_zone(r, "DEMAND", source="FALLBACK_NEAREST") for r in peaks if _num(r.get("center")) <= spot]
        demand = sorted(below, key=lambda r: abs(spot-_num(r.get("center"), spot)))[:3]
    if not supply:
        above = [normalize_pressure_zone(r, "SUPPLY", source="FALLBACK_NEAREST") for r in peaks if _num(r.get("center")) >= spot]
        supply = sorted(above, key=lambda r: abs(spot-_num(r.get("center"), spot)))[:3]

    # Final boundary normalization protects future callers if upstream logic changes.
    return normalize_pressure_zones(demand, "DEMAND"), normalize_pressure_zones(supply, "SUPPLY")


def _high_positioning(frame: pd.DataFrame, spot: float, atr: float, demand: list[dict], supply: list[dict]):
    if frame is None or frame.empty:
        return {}
    high = float(frame["High"].tail(min(len(frame), 160)).max())
    low = float(frame["Low"].tail(min(len(frame), 160)).min())
    threshold = high - max(0.5 * atr, (high-low)*0.08)
    rows = frame[frame["High"] >= threshold].copy()
    if rows.empty:
        rows = frame.tail(min(20, len(frame))).copy()
    prev = rows["Close"].shift(1).fillna(rows["Open"])
    buy_shares = []
    for (_, r), pc in zip(rows.iterrows(), prev):
        buy_shares.append(_estimate_buy_share(r, _num(pc, r.get("Open"))))
    rows["_buy_share"] = buy_shares
    rows["_tp"] = (rows["High"] + rows["Low"] + rows["Close"]) / 3.0
    buy_w = rows["Volume"].astype(float) * rows["_buy_share"]
    sell_w = rows["Volume"].astype(float) * (1.0 - rows["_buy_share"])
    buyer_entry = float(np.average(rows["_tp"], weights=np.maximum(buy_w, 1)))
    short_entry = float(np.average(rows["_tp"], weights=np.maximum(sell_w, 1)))
    demand_below = [z for z in demand if z["center"] < buyer_entry]
    supply_above = [z for z in supply if z["center"] > short_entry]
    buyer_stop_base = max([z["low"] for z in demand_below], default=buyer_entry - atr)
    short_stop_base = min([z["high"] for z in supply_above], default=high)
    buyer_stop = min(buyer_entry - max(0.18*atr, spot*0.0015), buyer_stop_base - 0.15*atr)
    short_stop = max(short_entry + max(0.18*atr, spot*0.0015), short_stop_base + 0.15*atr, high + 0.10*atr)
    buyer_risk = max(0.01, buyer_entry - buyer_stop)
    short_risk = max(0.01, short_stop - short_entry)
    return {
        "recent_high": round(high, 4), "recent_low": round(low, 4),
        "estimated_high_buyers_entry": round(buyer_entry, 4),
        "estimated_high_buyers_stop": round(buyer_stop, 4),
        "estimated_high_buyers_tp_1_5r": round(buyer_entry + 1.5*buyer_risk, 4),
        "estimated_high_buyers_tp_2r": round(buyer_entry + 2.0*buyer_risk, 4),
        "estimated_high_shorts_entry": round(short_entry, 4),
        "estimated_high_shorts_stop": round(short_stop, 4),
        "estimated_high_shorts_tp_1_5r": round(short_entry - 1.5*short_risk, 4),
        "estimated_high_shorts_tp_2r": round(short_entry - 2.0*short_risk, 4),
        "high_band_estimated_buy_pct": round(float(buy_w.sum() / max((buy_w+sell_w).sum(),1) * 100), 1),
        "method": "Estimated from recent high-zone candles; actual trader identities/stops are not observable.",
    }


def _plan(side: str, spot: float, atr: float, demand: list[dict], supply: list[dict], context: dict):
    if side == "LONG":
        zone = demand[0] if demand else {"low": spot-0.6*atr, "high": spot-0.2*atr, "center": spot-0.4*atr, "strength": 35}
        entry_low = min(zone["low"], zone["high"]); entry_high = max(zone["low"], zone["high"])
        entry = min(spot, entry_high) if spot >= entry_low else spot
        stop = min(entry - 0.25*atr, entry_low - 0.22*atr)
        risk = max(0.01, entry-stop)
        t15, t20 = entry + 1.5*risk, entry + 2.0*risk
        obstacles = [z for z in supply if z["center"] > entry]
        status = "ENTRY AREA" if entry_low <= spot <= entry_high + 0.18*atr else "WAIT FOR PULLBACK" if spot > entry_high else "WAIT FOR RECLAIM"
    else:
        zone = supply[0] if supply else {"low": spot+0.2*atr, "high": spot+0.6*atr, "center": spot+0.4*atr, "strength": 35}
        entry_low = min(zone["low"], zone["high"]); entry_high = max(zone["low"], zone["high"])
        entry = max(spot, entry_low) if spot <= entry_high else spot
        stop = max(entry + 0.25*atr, entry_high + 0.22*atr)
        risk = max(0.01, stop-entry)
        t15, t20 = entry - 1.5*risk, entry - 2.0*risk
        obstacles = [z for z in demand if z["center"] < entry]
        status = "ENTRY AREA" if entry_low - 0.18*atr <= spot <= entry_high else "WAIT FOR BOUNCE" if spot < entry_low else "WAIT FOR REJECTION"
    return {
        "side": side, "status": status,
        "entry_zone_low": round(entry_low,4), "entry_zone_high": round(entry_high,4), "reference_entry": round(entry,4),
        "stop": round(stop,4), "risk_per_share": round(risk,4),
        "target_1_5r": round(t15,4), "target_2r": round(t20,4),
        "zone_strength": round(_zone_strength(zone, "DEMAND" if side == "LONG" else "SUPPLY"),1),
        "nearest_obstacle": round(obstacles[0]["center"],4) if obstacles else None,
        "technical_trend": context.get("trend"),
    }


def _cluster_levels(levels: list[dict], tolerance: float, spot: float):
    valid = sorted([x for x in levels if _num(x.get("price")) > 0], key=lambda x: x["price"])
    clusters = []
    for item in valid:
        p = float(item["price"])
        if not clusters or abs(p - clusters[-1]["price"]) > tolerance:
            clusters.append({"price": p, "items": [item]})
        else:
            c = clusters[-1]
            prices = [x["price"] for x in c["items"]] + [p]
            c["items"].append(item); c["price"] = float(np.mean(prices))
    out = []
    for c in clusters:
        buy = sum(float(x.get("buy_pressure",0)) for x in c["items"])
        sell = sum(float(x.get("sell_pressure",0)) for x in c["items"])
        sources = [str(x.get("source")) for x in c["items"]]
        net = buy - sell
        if buy > sell * 1.25:
            effect = "BUY / SQUEEZE PRESSURE"
        elif sell > buy * 1.25:
            effect = "SELL / FLUSH PRESSURE"
        else:
            effect = "TWO-WAY / STALL ZONE"
        out.append({
            "price": round(c["price"],4), "distance_pct": round((c["price"]/spot-1)*100,2),
            "buy_pressure": round(buy,1), "sell_pressure": round(sell,1), "net_pressure": round(net,1),
            "stack_count": len(c["items"]), "effect": effect, "sources": sources,
        })
    return out


def _stack_map(spot: float, atr: float, long_plan: dict, short_plan: dict, demand: list[dict], supply: list[dict], high_pos: dict, gex: dict | None):
    levels = []
    def add(price, source, buy=0.0, sell=0.0):
        if price is not None and _num(price) > 0:
            levels.append({"price":float(price),"source":source,"buy_pressure":buy,"sell_pressure":sell})
    # Strategy/R:R targets and stops.
    add(long_plan["target_1_5r"], "Long TP 1.5R", sell=42)
    add(long_plan["target_2r"], "Long TP 2R", sell=52)
    add(long_plan["stop"], "Long stop", sell=55)
    add(short_plan["target_1_5r"], "Short TP / cover 1.5R", buy=42)
    add(short_plan["target_2r"], "Short TP / cover 2R", buy=52)
    add(short_plan["stop"], "Short stop / squeeze", buy=60)
    # Estimated recent positioning around the high.
    add(high_pos.get("estimated_high_buyers_stop"), "Recent high buyers' estimated stops", sell=58)
    add(high_pos.get("estimated_high_buyers_tp_1_5r"), "Recent high buyers' estimated TP 1.5R", sell=32)
    add(high_pos.get("estimated_high_buyers_tp_2r"), "Recent high buyers' estimated TP 2R", sell=38)
    add(high_pos.get("estimated_high_shorts_stop"), "Recent high shorts' estimated stops", buy=62)
    add(high_pos.get("estimated_high_shorts_tp_1_5r"), "Recent high shorts' estimated TP 1.5R", buy=32)
    add(high_pos.get("estimated_high_shorts_tp_2r"), "Recent high shorts' estimated TP 2R", buy=38)
    add(high_pos.get("recent_high"), "Recent high", sell=25)
    add(high_pos.get("recent_low"), "Recent low", buy=25)
    for z in demand[:3]:
        add(z["center"], "Demand / buy-volume node", buy=30 + _zone_strength(z, "DEMAND")*0.25)
    for z in supply[:3]:
        add(z["center"], "Supply / sell-volume node", sell=30 + _zone_strength(z, "SUPPLY")*0.25)
    gex = gex or {}
    if gex.get("available"):
        add(gex.get("call_wall"), "Naive GEX call wall", sell=48)
        add(gex.get("put_wall"), "Naive GEX put wall", buy=48)
        add(gex.get("gamma_magnet"), "Naive gamma magnet", buy=18, sell=18)
        add(gex.get("zero_gamma_spot"), "Naive zero-gamma transition", buy=15, sell=15)
    tol = max(0.22*atr, spot*0.0025)
    clusters = _cluster_levels(levels, tol, spot)
    return sorted(clusters, key=lambda r: r["price"])


def _simulation(spot: float, atr: float, bias_score: float, clusters: list[dict], gex: dict | None):
    gex = gex or {}
    regime = str(gex.get("regime", "NEAR-NEUTRAL GEX"))
    if "NEGATIVE" in regime:
        vol_factor = 1.30; regime_note = "Negative GEX amplifies moves in the naive model."
    elif "POSITIVE" in regime:
        vol_factor = 0.82; regime_note = "Positive GEX dampens moves in the naive model."
    else:
        vol_factor = 1.0; regime_note = "Near-neutral GEX gives little damping/amplification assumption."
    base_range = max(atr, spot*0.012) * vol_factor
    low = spot - 1.15*base_range; high = spot + 1.15*base_range
    up = [c for c in clusters if c["price"] > spot][:5]
    down = sorted([c for c in clusters if c["price"] < spot], key=lambda c:c["price"], reverse=True)[:5]

    def first_stall(rows, side):
        if not rows: return None
        if side == "UP":
            for c in rows:
                if c["sell_pressure"] >= c["buy_pressure"]*0.9 or c["stack_count"] >= 3:
                    return c
        else:
            for c in rows:
                if c["buy_pressure"] >= c["sell_pressure"]*0.9 or c["stack_count"] >= 3:
                    return c
        return rows[0]

    up_stall = first_stall(up, "UP"); down_stall = first_stall(down, "DOWN")
    directional_move = base_range * np.clip(abs(bias_score)/65.0, 0.15, 1.0)
    perceived = spot + (directional_move if bias_score > 8 else -directional_move if bias_score < -8 else 0.0)
    if bias_score > 8 and up_stall:
        perceived = min(perceived, up_stall["price"])
    elif bias_score < -8 and down_stall:
        perceived = max(perceived, down_stall["price"])
    path = [{"step":0,"price":round(spot,4),"event":"Current price","net_pressure":round(bias_score,1)}]
    primary = up if bias_score >= 0 else down
    for i,c in enumerate(primary[:4],1):
        path.append({"step":i,"price":c["price"],"event":c["effect"]+" · "+", ".join(c["sources"][:2]),"net_pressure":c["net_pressure"]})
    return {
        "range_low": round(low,4), "range_high": round(high,4),
        "pressure_estimate_price": round(float(perceived),4),
        "pressure_estimate_change_pct": round((float(perceived)/spot-1)*100,2),
        "upside_first_stall": up_stall, "downside_first_stall": down_stall,
        "path": path, "gex_volatility_factor": round(vol_factor,2), "gex_note": regime_note,
        "note": "Pressure simulation only; it is not a forecast or executable order-book model.",
    }


def analyze_volume_positioning_from_frames(
    ticker: str,
    intraday: pd.DataFrame,
    daily: pd.DataFrame,
    current_price: float | None = None,
    gex: dict | None = None,
    config: dict | None = None,
) -> dict:
    config = config or {}
    ticker = ticker.upper().strip()
    frame = _flat(intraday, ticker)
    daily = _flat(daily, ticker)
    if frame.empty or len(frame) < 12:
        return {"ticker":ticker,"available":False,"reason":"insufficient intraday volume data"}
    spot = _num(current_price, _num(frame["Close"].iloc[-1]))
    if spot <= 0:
        return {"ticker":ticker,"available":False,"reason":"current price unavailable"}
    bins = int(config.get("volume_pressure_bins", 28))
    half_life = float(config.get("volume_pressure_half_life_days", 4.0))
    atr = _daily_atr(daily, spot)
    profile, poc, weighted_buy, balance = _build_profile(frame, spot, bins, half_life)
    if not profile:
        return {"ticker":ticker,"available":False,"reason":"volume profile unavailable"}
    if config.get("volume_pressure_bars_only", False):
        # Chart-local/historical analysis must never consult today's live tape.
        live_tape_flow = {"available": False, "source": "Chart OHLCV only"}
        gc_volume_confirmation = {"available": False, "reason": "Chart OHLCV only"}
    else:
        profile, balance, live_tape_flow = _blend_tape_flow_into_profile(profile, balance, ticker, config)
        balance, gc_volume_confirmation = _blend_gc_confirmation(balance, ticker, config)
    demand, supply = _zones(profile, spot)
    demand = normalize_pressure_zones(demand, "DEMAND")
    supply = normalize_pressure_zones(supply, "SUPPLY")
    context = _technical_context(daily, spot)
    high_pos = _high_positioning(frame, spot, atr, demand, supply)
    long_plan = _plan("LONG", spot, atr, demand, supply, context)
    short_plan = _plan("SHORT", spot, atr, demand, supply, context)

    poc_price = _num((poc or {}).get("center"), spot)
    location_score = np.clip((spot/poc_price - 1.0) / max(atr/spot, 0.003) * 15.0, -18, 18) if poc_price > 0 else 0.0
    near_demand = _zone_strength(demand[0], "DEMAND") if demand else 0.0
    near_supply = _zone_strength(supply[0], "SUPPLY") if supply else 0.0
    zone_score = np.clip((near_demand-near_supply)*0.18, -15, 15)
    volume_score = np.clip(balance*0.85, -45, 45)
    technical_score = np.clip(context.get("score",0)*0.65, -25, 25)
    bias_score = float(np.clip(volume_score + technical_score + location_score + zone_score, -100, 100))
    bias = "LONG" if bias_score >= 22 else "SHORT" if bias_score <= -22 else "BALANCED / WAIT"

    clusters = _stack_map(spot, atr, long_plan, short_plan, demand, supply, high_pos, gex)
    sim = _simulation(spot, atr, bias_score, clusters, gex)
    up_clusters = [c for c in clusters if c["price"] > spot]
    down_clusters = sorted([c for c in clusters if c["price"] < spot], key=lambda c:c["price"], reverse=True)

    preferred = long_plan if bias == "LONG" else short_plan if bias == "SHORT" else None
    confidence = min(95.0, 45.0 + abs(bias_score)*0.35 + min(15.0, len(frame)/40.0))
    if not gex or not gex.get("available"):
        confidence -= 7

    return {
        "ticker": ticker, "available": True, "timestamp": datetime.now(NY).isoformat(timespec="seconds"),
        "spot": round(spot,4), "atr14": round(atr,4), "interval": config.get("volume_pressure_interval","15m"),
        "bars_analyzed": int(len(frame)), "profile_bins": len(profile),
        "bias": bias, "pressure_score": round(bias_score,1), "confidence": round(max(20,confidence),1),
        "estimated_recent_buy_sell_balance_pct": round(balance,1),
        "live_tape_flow": live_tape_flow,
        "gc_volume_confirmation": gc_volume_confirmation,
        "volume_direction_source": (
            "XAUUSD spot OHLCV + COMEX GC traded-volume confirmation" if gc_volume_confirmation.get("available")
            else (live_tape_flow.get("source") if live_tape_flow.get("available") else "OHLCV aggressive-flow proxy")
        ),
        "poc_price": round(poc_price,4), "technical_context": context,
        "gex_context": {
            "available": bool((gex or {}).get("available")), "regime": (gex or {}).get("regime"),
            "call_wall": (gex or {}).get("call_wall"), "put_wall": (gex or {}).get("put_wall"),
            "zero_gamma_spot": (gex or {}).get("zero_gamma_spot"), "gamma_magnet": (gex or {}).get("gamma_magnet"),
            "method_note": (gex or {}).get("method_note"),
        },
        "long_plan": long_plan, "short_plan": short_plan, "preferred_plan": preferred,
        "demand_zones": demand, "supply_zones": supply, "volume_profile": profile,
        "zone_schema_version": ZONE_SCHEMA_VERSION,
        "zone_context": summarize_zone_context({"available": True, "ticker": ticker, "interval": config.get("volume_pressure_interval","15m"), "bias": bias, "pressure_score": bias_score, "spot": spot, "demand_zones": demand, "supply_zones": supply}, spot),
        "recent_high_positioning": high_pos,
        "pressure_clusters": clusters,
        "upside_clusters": up_clusters[:6], "downside_clusters": down_clusters[:6],
        "simulation": sim,
        "simple_result": {
            "bias": bias,
            "entry": None if preferred is None else preferred["reference_entry"],
            "stop": None if preferred is None else preferred["stop"],
            "target_1_5r": None if preferred is None else preferred["target_1_5r"],
            "target_2r": None if preferred is None else preferred["target_2r"],
            "likely_upside_squeeze_or_selloff": up_clusters[0]["price"] if up_clusters else None,
            "likely_downside_flush_or_cover": down_clusters[0]["price"] if down_clusters else None,
        },
        "limitations": [
            "When Massive real-time trades+NBBO are configured, recent stock prints are classified at/near ask vs bid and blended into the OHLCV profile. Otherwise buy/sell volume remains an OHLCV aggressive-flow proxy. For XAUUSD, an optional COMEX GC layer can blend centralized exchange-traded gold futures flow into the directional balance without substituting the GC price for XAUUSD. Neither method identifies trader identity or hidden orders.",
            "Actual stop-loss and take-profit orders are not visible; stop/TP clusters are inferred from R:R geometry, recent highs/lows, volume nodes and naive GEX levels.",
            "Naive GEX assumes calls positive and puts negative and does not observe dealer inventory, so it is a volatility/positioning overlay rather than a directional forecast.",
            "The simulated pressure path is scenario analysis, not a price prediction.",
        ],
    }




def _resample_stack_frame(frame: pd.DataFrame, tf: str) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    if tf == "1m":
        return frame.copy()
    rules={"2m":"2min","5m":"5min","10m":"10min","15m":"15min","30m":"30min","1h":"1h","4h":"4h"}
    rule=rules.get(tf)
    if not rule:
        return pd.DataFrame()
    agg={"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"}
    out=frame.resample(rule,origin="start_day",offset="4h").agg(agg)
    return out.dropna(subset=["Open","High","Low","Close","Volume"])


def _cascade_atr(frame: pd.DataFrame, timeframe: str = "5m", length: int = 14) -> float:
    """Robust recent ATR used only to normalize cascade geometry.

    This intentionally uses past OHLC bars only.  It does not use future bars or
    alter saved profile values; callers can use the returned scale as an
    effective calculation layer.
    """
    if frame is None or frame.empty:
        return 0.0
    tf=str(timeframe or "5m").lower()
    if tf=="1m":
        x=frame.copy()
    else:
        x=_resample_stack_frame(frame,tf)
    if x is None or len(x)<max(5,int(length)//2):
        return 0.0
    h=pd.to_numeric(x["High"],errors="coerce")
    l=pd.to_numeric(x["Low"],errors="coerce")
    c=pd.to_numeric(x["Close"],errors="coerce")
    pc=c.shift(1)
    tr=pd.concat([(h-l).abs(),(h-pc).abs(),(l-pc).abs()],axis=1).max(axis=1)
    atr=tr.rolling(max(5,int(length)),min_periods=max(3,int(length)//2)).mean().dropna()
    if atr.empty:
        atr=tr.dropna()
    if atr.empty:
        return 0.0
    # Median of the latest readings is less sensitive to one news spike than a
    # single final ATR value, which matters a lot on gold.
    return max(0.0,float(atr.tail(8).median()))


def _cascade_effective_risk_ladder(
    ticker: str, base_ladder: list[float], frame: pd.DataFrame, calibration_timeframe: str = "5m",
    target_atr_fraction: float = 0.33,
) -> tuple[list[float], dict]:
    """Return an ATR-normalized XAUUSD ladder while preserving its saved shape.

    The user's 0.03/0.05/.../0.75 ladder remains the source ladder.  On XAUUSD
    an absolute-dollar ladder that small can sit inside normal candle noise, so
    the whole shape is multiplied until its median reaches the selected fraction
    of recent ATR on the prediction timeframe. Equities and percent-risk profiles remain
    unchanged.
    """
    base=sorted(set(float(x) for x in base_ladder if float(x)>0))
    atr_fraction=float(np.clip(float(target_atr_fraction or 0.33),0.10,1.00))
    meta={"enabled":False,"timeframe":str(calibration_timeframe or "5m"),"atr":0.0,"scale":1.0,"base_ladder":base,"atr_fraction":atr_fraction}
    if not yf.is_spot_gold(ticker) or not base:
        return base,meta
    atr=_cascade_atr(frame,calibration_timeframe,14)
    meta["atr"]=round(float(atr),6)
    if atr<=0:
        return base,meta
    med=float(np.median(base))
    if med<=0:
        return base,meta
    target_median=max(0.10,float(atr)*atr_fraction)
    scale=float(np.clip(target_median/med,1.0,80.0))
    effective=sorted(set(round(float(x)*scale,6) for x in base if float(x)>0))
    meta.update({"enabled":scale>1.000001,"scale":round(scale,6),"target_median":round(target_median,6),"effective_ladder":effective})
    return effective,meta


def _download_stack_base_frames(ticker: str, cache_seconds: int = 25) -> tuple[pd.DataFrame,pd.DataFrame]:
    key=str(ticker).upper().strip()
    now=time()
    cached=_STACK_FRAME_CACHE.get(key)
    if cached and now-float(cached[0]) <= max(5,int(cache_seconds)):
        return cached[1].copy(),cached[2].copy()

    one=yf.download(
        key,period="7d",interval="1m",prepost=True,
        auto_adjust=True,progress=False,threads=False,
    )
    one=_flat(one,key)
    daily=yf.download(
        key,period="6mo",interval="1d",prepost=False,
        auto_adjust=True,progress=False,threads=False,
    )
    daily=_flat(daily,key)

    if not one.empty and isinstance(one.index,pd.DatetimeIndex):
        idx=one.index
        try:
            idx=idx.tz_localize("UTC").tz_convert(NY) if idx.tz is None else idx.tz_convert(NY)
            one.index=idx
        except Exception:
            pass
    _STACK_FRAME_CACHE[key]=(now,one.copy(),daily.copy())
    return one,daily


def _stop_candidates_from_pressure_result(result: dict, tf: str) -> list[dict]:
    if not result or not result.get("available"):
        return []
    scope=STACK_TF_SCOPE.get(tf,"MINOR")
    tf_weight=float(STACK_TF_WEIGHT.get(tf,1.0))
    rows=[]
    lp=result.get("long_plan") or {}
    sp=result.get("short_plan") or {}
    hp=result.get("recent_high_positioning") or {}

    def add(price,flow,source,base_strength,structure_strength=50.0):
        p=_num(price,0.0)
        if p <= 0:
            return
        ss=float(np.clip(_num(structure_strength,50.0),0.0,100.0))
        weighted=float(base_strength)*tf_weight*(0.65+0.35*ss/100.0)
        rows.append({
            "timeframe":tf,
            "scope":scope,
            "price":round(p,4),
            "conversion_flow":flow,
            "next_side":"LONG" if flow=="BUY" else "SHORT",
            "source":source,
            "base_strength":round(float(base_strength),1),
            "structure_strength":round(ss,1),
            "timeframe_weight":round(tf_weight,2),
            "weighted_strength":round(weighted,2),
        })

    add(lp.get("stop"),"SELL","LONG structural stop",55,lp.get("zone_strength",50))
    add(sp.get("stop"),"BUY","SHORT structural stop / squeeze",60,sp.get("zone_strength",50))
    high_buy_pct=_num(hp.get("high_band_estimated_buy_pct"),50.0)
    add(hp.get("estimated_high_buyers_stop"),"SELL","Recent-high buyers weighted stop",58,high_buy_pct)
    add(hp.get("estimated_high_shorts_stop"),"BUY","Recent-high shorts weighted stop",62,100.0-high_buy_pct)
    return rows


def _mark_stop_hits(stops: list[dict], prev_close: float, latest_bar: pd.Series | None, previous_spot: float | None, current_spot: float) -> list[dict]:
    out=[]
    bar_low=_num(latest_bar.get("Low"),current_spot) if latest_bar is not None else current_spot
    bar_high=_num(latest_bar.get("High"),current_spot) if latest_bar is not None else current_spot
    for stop in stops:
        row=dict(stop)
        level=float(row["price"])
        flow=row["conversion_flow"]
        if flow=="SELL":
            bar_hit=prev_close > level and bar_low <= level
            live_hit=(previous_spot is not None and float(previous_spot)>level and current_spot<=level)
        else:
            bar_hit=prev_close < level and bar_high >= level
            live_hit=(previous_spot is not None and float(previous_spot)<level and current_spot>=level)
        distance_pct=(level/current_spot-1.0)*100.0 if current_spot>0 else 0.0
        near=abs(distance_pct) <= 0.20
        row.update({
            "bar_hit":bool(bar_hit),
            "live_hit":bool(live_hit),
            "hit":bool(bar_hit or live_hit),
            "near":bool(near),
            "distance_pct":round(distance_pct,3),
            "status":"HIT" if (bar_hit or live_hit) else "NEAR" if near else "ACTIVE",
        })
        out.append(row)
    return out


def _cluster_weighted_stops(rows: list[dict], tolerance: float) -> list[dict]:
    if not rows:
        return []
    tol=max(float(tolerance),1e-6)
    ordered=sorted(rows,key=lambda x:float(x["price"]))
    buckets=[]
    for row in ordered:
        p=float(row["price"])
        if not buckets or abs(p-float(buckets[-1]["center"])) > tol:
            buckets.append({"center":p,"items":[row]})
        else:
            b=buckets[-1]
            b["items"].append(row)
            weights=[max(float(x.get("weighted_strength",1)),1e-9) for x in b["items"]]
            prices=[float(x["price"]) for x in b["items"]]
            b["center"]=float(np.average(prices,weights=weights))
    out=[]
    for b in buckets:
        items=b["items"]
        buy=sum(float(x.get("weighted_strength",0)) for x in items if x.get("conversion_flow")=="BUY")
        sell=sum(float(x.get("weighted_strength",0)) for x in items if x.get("conversion_flow")=="SELL")
        total=buy+sell
        effect="BUY STOP CONVERSION" if buy>sell*1.15 else "SELL STOP CONVERSION" if sell>buy*1.15 else "TWO-WAY STOP CONVERSION"
        scopes=sorted(set(str(x.get("scope")) for x in items))
        tfs=sorted(set(str(x.get("timeframe")) for x in items),key=lambda x:STACK_TIMEFRAMES.index(x) if x in STACK_TIMEFRAMES else 99)
        out.append({
            "price":round(float(b["center"]),4),
            "low":round(min(float(x["price"]) for x in items),4),
            "high":round(max(float(x["price"]) for x in items),4),
            "buy_weight":round(buy,2),
            "sell_weight":round(sell,2),
            "weighted_strength":round(total,2),
            "net_weight":round(buy-sell,2),
            "stack_count":len(items),
            "effect":effect,
            "scopes":scopes,
            "timeframes":tfs,
            "hit":any(bool(x.get("hit")) for x in items),
            "bar_hit":any(bool(x.get("bar_hit")) for x in items),
            "live_hit":any(bool(x.get("live_hit")) for x in items),
            "sources":[f"{x.get('timeframe')} {x.get('source')}" for x in items],
            "items":items,
        })
    return out


def _cluster_mtf_pressure(results: list[dict], tolerance: float) -> list[dict]:
    levels=[]
    for row in results:
        tf=row.get("timeframe")
        weight=float(STACK_TF_WEIGHT.get(tf,1.0))
        for c in (row.get("analysis") or {}).get("pressure_clusters",[]):
            levels.append({
                "price":float(c.get("price",0)),
                "buy_weight":float(c.get("buy_pressure",0))*weight,
                "sell_weight":float(c.get("sell_pressure",0))*weight,
                "timeframe":tf,
                "scope":STACK_TF_SCOPE.get(tf,"MINOR"),
                "sources":[f"{tf} {s}" for s in c.get("sources",[])],
            })
    if not levels:
        return []
    ordered=sorted([x for x in levels if x["price"]>0],key=lambda x:x["price"])
    buckets=[]
    for row in ordered:
        if not buckets or abs(row["price"]-buckets[-1]["center"])>tolerance:
            buckets.append({"center":row["price"],"items":[row]})
        else:
            b=buckets[-1]
            b["items"].append(row)
            weights=[max(x["buy_weight"]+x["sell_weight"],1e-9) for x in b["items"]]
            b["center"]=float(np.average([x["price"] for x in b["items"]],weights=weights))
    out=[]
    for b in buckets:
        items=b["items"]
        buy=sum(x["buy_weight"] for x in items); sell=sum(x["sell_weight"] for x in items)
        total=buy+sell
        effect="BUY / SQUEEZE" if buy>sell*1.2 else "SELL / FLUSH" if sell>buy*1.2 else "TWO-WAY"
        out.append({
            "price":round(float(b["center"]),4),
            "buy_weight":round(buy,2),"sell_weight":round(sell,2),
            "weighted_strength":round(total,2),"net_weight":round(buy-sell,2),
            "effect":effect,
            "stack_count":len(items),
            "timeframes":sorted(set(x["timeframe"] for x in items),key=lambda x:STACK_TIMEFRAMES.index(x) if x in STACK_TIMEFRAMES else 99),
            "scopes":sorted(set(x["scope"] for x in items)),
            "sources":[s for x in items for s in x["sources"]],
        })
    return out


def _compare_stack_sets(current: list[dict], previous: list[dict], tolerance: float) -> list[dict]:
    tol=max(float(tolerance),1e-6)
    used=set()
    out=[]
    for cur in current:
        cp=float(cur["price"])
        best_i=None;best_dist=None
        for i,prev in enumerate(previous or []):
            if i in used: continue
            dist=abs(cp-float(prev.get("price",0)))
            if dist<=tol and (best_dist is None or dist<best_dist):
                best_i=i;best_dist=dist
        if best_i is None:
            out.append({**cur,"previous_strength":0.0,"falloff_pct":-100.0,"falloff_state":"NEW / BUILDING"})
            continue
        used.add(best_i)
        prev=previous[best_i]
        ps=max(float(prev.get("weighted_strength",0)),1e-9)
        cs=float(cur.get("weighted_strength",0))
        fall=(ps-cs)/ps*100.0
        state="FALLING OFF" if fall>=20 else "BUILDING" if fall<=-20 else "STABLE"
        out.append({**cur,"previous_strength":round(ps,2),"falloff_pct":round(fall,1),"falloff_state":state})
    for i,prev in enumerate(previous or []):
        if i in used: continue
        out.append({
            **prev,
            "weighted_strength":0.0,
            "previous_strength":round(float(prev.get("weighted_strength",0)),2),
            "falloff_pct":100.0,
            "falloff_state":"FELL OFF / DISAPPEARED",
        })
    return sorted(out,key=lambda x:float(x.get("price",0)))


def analyze_multitimeframe_stack_conversions(
    ticker: str,
    current_price: float | None = None,
    timeframes: list[str] | None = None,
    recent_bars: int = 240,
    bins: int = 28,
    half_life_days: float = 1.5,
    previous_snapshot: dict | None = None,
    previous_spot: float | None = None,
    merge_tolerance: float | None = None,
    include_chart_rows: bool = False,
) -> dict:
    """Re-analyze recent 1m/2m/10m/15m/1h/4h pressure stacks and weighted stop conversions."""
    ticker=str(ticker or "").upper().strip()
    if not ticker:
        raise ValueError("Ticker is required.")
    selected=[tf for tf in (timeframes or STACK_TIMEFRAMES) if tf in STACK_TIMEFRAMES]
    if not selected:
        raise ValueError("Choose at least one stack timeframe.")
    recent_bars=max(60,min(1200,int(recent_bars)))
    one,daily=_download_stack_base_frames(ticker)
    if one.empty:
        return {"ticker":ticker,"available":False,"reason":"No 1m history available for stack tracking."}
    spot=_num(current_price,_num(one["Close"].iloc[-1]))
    if spot<=0:
        return {"ticker":ticker,"available":False,"reason":"Current price unavailable."}
    tol=float(merge_tolerance) if merge_tolerance is not None else max(0.01,spot*0.00075)

    tf_results=[]
    all_stops=[]
    bar_pressure_falloff=[]
    for tf in selected:
        frame=_resample_stack_frame(one,tf).tail(recent_bars).copy()
        if len(frame)<20:
            tf_results.append({"timeframe":tf,"scope":STACK_TF_SCOPE.get(tf),"available":False,"reason":"Insufficient bars"})
            continue
        cfg={"volume_pressure_interval":tf,"volume_pressure_bins":int(bins),"volume_pressure_half_life_days":float(half_life_days)}
        current=analyze_volume_positioning_from_frames(ticker,frame,daily,current_price=spot,gex=None,config=cfg)
        prior_frame=frame.iloc[:-1].copy()
        prior_spot=_num(prior_frame["Close"].iloc[-1],spot) if not prior_frame.empty else spot
        prior=analyze_volume_positioning_from_frames(ticker,prior_frame,daily,current_price=prior_spot,gex=None,config=cfg) if len(prior_frame)>=12 else {}
        latest_bar=frame.iloc[-1] if not frame.empty else None
        prev_close=_num(frame["Close"].iloc[-2],spot) if len(frame)>=2 else spot
        stops=_stop_candidates_from_pressure_result(prior if prior.get("available") else current,tf)
        stops=_mark_stop_hits(stops,prev_close,latest_bar,previous_spot,spot)
        all_stops.extend(stops)

        current_clusters=[]
        for c in current.get("pressure_clusters",[]) if current.get("available") else []:
            current_clusters.append({
                "price":float(c.get("price",0)),
                "buy_weight":float(c.get("buy_pressure",0))*STACK_TF_WEIGHT.get(tf,1.0),
                "sell_weight":float(c.get("sell_pressure",0))*STACK_TF_WEIGHT.get(tf,1.0),
                "weighted_strength":(float(c.get("buy_pressure",0))+float(c.get("sell_pressure",0)))*STACK_TF_WEIGHT.get(tf,1.0),
                "effect":c.get("effect"),
                "timeframes":[tf],
                "scopes":[STACK_TF_SCOPE.get(tf)],
                "sources":[f"{tf} {s}" for s in c.get("sources",[])],
            })
        prior_clusters=[]
        for c in prior.get("pressure_clusters",[]) if prior.get("available") else []:
            prior_clusters.append({
                "price":float(c.get("price",0)),
                "buy_weight":float(c.get("buy_pressure",0))*STACK_TF_WEIGHT.get(tf,1.0),
                "sell_weight":float(c.get("sell_pressure",0))*STACK_TF_WEIGHT.get(tf,1.0),
                "weighted_strength":(float(c.get("buy_pressure",0))+float(c.get("sell_pressure",0)))*STACK_TF_WEIGHT.get(tf,1.0),
                "effect":c.get("effect"),
                "timeframes":[tf],
                "scopes":[STACK_TF_SCOPE.get(tf)],
                "sources":[f"{tf} {s}" for s in c.get("sources",[])],
            })
        tf_falloff=_compare_stack_sets(current_clusters,prior_clusters,tol)
        bar_pressure_falloff.extend([{**x,"timeframe":tf,"scope":STACK_TF_SCOPE.get(tf)} for x in tf_falloff])

        chart_extra = {}
        if include_chart_rows:
            from chart_research import serialize_bars
            chart_extra = {"chart_rows": serialize_bars(frame,480)}
        tf_results.append({
            **chart_extra,
            "timeframe":tf,
            "scope":STACK_TF_SCOPE.get(tf),
            "available":bool(current.get("available")),
            "bars":len(frame),
            "analysis":current,
            "prior_analysis":prior,
            "weighted_stops":stops,
            "bar_stack_falloff":tf_falloff,
        })

    weighted_stop_clusters=_cluster_weighted_stops(all_stops,tol)
    aggregate_clusters=_cluster_mtf_pressure(tf_results,tol)

    prev_clusters=(previous_snapshot or {}).get("aggregate_clusters",[]) if previous_snapshot else []
    live_falloff=_compare_stack_sets(aggregate_clusters,prev_clusters,tol) if previous_snapshot else [
        {**x,"previous_strength":None,"falloff_pct":None,"falloff_state":"BASELINE"} for x in aggregate_clusters
    ]

    triggered=[]
    for stop in all_stops:
        if not stop.get("hit"):
            continue
        triggered.append({
            "price":float(stop["price"]),
            "next_side":stop["next_side"],
            "conversion_flow":stop["conversion_flow"],
            "weight":float(stop["weighted_strength"]),
            "scope":stop["scope"],
            "timeframe":stop["timeframe"],
            "source":stop["source"],
            "trigger":"LIVE CROSS" if stop.get("live_hit") else "LATEST BAR CROSS",
        })

    return {
        "ticker":ticker,
        "available":True,
        "spot":round(spot,4),
        "selected_timeframes":selected,
        "minor_timeframes":[tf for tf in selected if STACK_TF_SCOPE.get(tf)=="MINOR"],
        "major_timeframes":[tf for tf in selected if STACK_TF_SCOPE.get(tf)=="MAJOR"],
        "recent_bars":recent_bars,
        "merge_tolerance":tol,
        "timeframes":tf_results,
        "weighted_stops":all_stops,
        "weighted_stop_clusters":weighted_stop_clusters,
        "aggregate_clusters":aggregate_clusters,
        "bar_stack_falloff":bar_pressure_falloff,
        "live_stack_falloff":live_falloff,
        "triggered_stop_seeds":triggered,
        "analyzed_at":datetime.now(NY).isoformat(timespec="seconds"),
        "method_note":(
            "1m/2m are MINOR and 10m/15m/1h/4h are MAJOR by default. Stop weights combine the source stop type, timeframe weight, "
            "and underlying zone/high-band strength. Latest-bar hits use the prior close plus current bar High/Low; live hits use "
            "the prior refresh spot versus current spot. Falloff compares weighted stack pressure at nearby prices; a disappearing "
            "cluster is 100% falloff. These remain inferred OHLCV pressure/stop scenarios, not observed hidden orders."
        ),
    }


def _cluster_conversion_points(points: list[dict], tolerance: float) -> list[dict]:
    """Merge nearby conversion prices for display without altering the underlying paths."""
    if not points:
        return []
    tol=max(float(tolerance or 0.0),1e-9)
    rows=sorted(points,key=lambda x:float(x["price"]))
    clusters=[]
    for row in rows:
        price=float(row["price"])
        stage_num=int(row.get("resolved_on_stage",row.get("stage",0)))
        if not clusters or abs(price-float(clusters[-1]["center"])) > tol:
            clusters.append({
                "stage":stage_num,
                "stages":[stage_num],
                "conversion_flow":str(row["conversion_flow"]),
                "center":price,
                "low":price,
                "high":price,
                "stack_count":1,
                "weighted_strength":float(row.get("weight",1.0)),
                "path_ids":[row.get("path_id")],
                "source_sides":[row.get("side")],
            })
        else:
            c=clusters[-1]
            n=int(c["stack_count"])
            old_w=max(float(c.get("weighted_strength",0.0)),1e-12)
            new_w=max(float(row.get("weight",1.0)),0.0)
            c["center"]=(float(c["center"])*old_w+price*new_w)/max(old_w+new_w,1e-12)
            c["low"]=min(float(c["low"]),price)
            c["high"]=max(float(c["high"]),price)
            c["stack_count"]=n+1
            c["weighted_strength"]=old_w+new_w
            c["path_ids"].append(row.get("path_id"))
            if stage_num not in c["stages"]:
                c["stages"].append(stage_num)
            if row.get("side") not in c["source_sides"]:
                c["source_sides"].append(row.get("side"))
    return clusters



CASCADE_STANDARD_RISK_LADDER = [0.03, 0.05, 0.075, 0.15, 0.30, 0.60, 0.75]


def _cascade_liquidity_tf(window_minutes: float) -> str:
    m=max(float(window_minutes),1.0)
    if m <= 90:
        return "1m"
    if m <= 240:
        return "2m"
    if m <= 720:
        return "10m"
    if m <= 1440:
        return "15m"
    if m <= 4320:
        return "1h"
    return "4h"


def _cascade_window_frame(one: pd.DataFrame, window_minutes: float) -> pd.DataFrame:
    if one is None or one.empty:
        return pd.DataFrame()
    x=one.copy()
    if isinstance(x.index,pd.DatetimeIndex):
        try:
            end=x.index.max()
            start=end-pd.Timedelta(minutes=max(float(window_minutes),1.0))
            x=x.loc[x.index>=start].copy()
        except Exception:
            pass
    return x


def _cascade_major_reward_line(
    anchor: float,
    direction: str,
    one: pd.DataFrame,
    daily: pd.DataFrame,
    window_minutes: float,
    bins: int = 28,
) -> tuple[float, list[dict]]:
    """Find nearest meaningful reward/support-resistance line using recent liquidity.

    DOWN prefers strong 1h/4h demand below the stack. UP prefers strong 1h/4h
    supply above it. Local swing structure is included as a fallback.
    """
    direction=str(direction).upper()
    candidates=[]
    for tf in ("4h","1h","15m","10m"):
        frame=_resample_stack_frame(one,tf)
        if frame.empty or len(frame)<12:
            continue
        # Keep enough context for the major line even when the user selects a short
        # auto-fill time window.
        keep=max(24,min(240,int(math.ceil(window_minutes/max({"10m":10,"15m":15,"1h":60,"4h":240}[tf],1)))+18))
        frame=frame.tail(keep)
        cfg={"volume_pressure_interval":tf,"volume_pressure_bins":int(bins),"volume_pressure_half_life_days":1.5}
        try:
            result=analyze_volume_positioning_from_frames(
                "AUTO",frame,daily,current_price=anchor,gex=None,config=cfg
            )
        except Exception:
            result={}
        if not result.get("available"):
            continue
        zones=result.get("demand_zones",[]) if direction=="DOWN" else result.get("supply_zones",[])
        for zone in zones[:5]:
            level=_num(zone.get("center"),0.0)
            if level<=0:
                continue
            if direction=="DOWN" and level>=anchor:
                continue
            if direction=="UP" and level<=anchor:
                continue
            strength=_num(zone.get("strength"),_num(zone.get("volume_strength"),50))
            dist=abs(level-anchor)/max(anchor,1e-9)
            score=strength*float(STACK_TF_WEIGHT.get(tf,1.0))/(1.0+dist*18.0)
            candidates.append({
                "price":level,"score":score,"timeframe":tf,
                "source":f"{tf} {'demand' if direction=='DOWN' else 'supply'}",
                "strength":strength,
            })

        # Structural high/low close/wick candidate.
        if direction=="DOWN":
            idx=frame["Low"].astype(float).idxmin()
            row=frame.loc[idx]
            for field,mult in (("Low",0.90),("Close",0.75)):
                level=_num(row.get(field),0)
                if 0<level<anchor:
                    candidates.append({
                        "price":level,"score":50*STACK_TF_WEIGHT.get(tf,1.0)*mult,
                        "timeframe":tf,"source":f"{tf} swing-low {field.lower()}","strength":50*mult,
                    })
        else:
            idx=frame["High"].astype(float).idxmax()
            row=frame.loc[idx]
            for field,mult in (("High",0.90),("Close",0.75)):
                level=_num(row.get(field),0)
                if level>anchor:
                    candidates.append({
                        "price":level,"score":50*STACK_TF_WEIGHT.get(tf,1.0)*mult,
                        "timeframe":tf,"source":f"{tf} swing-high {field.lower()}","strength":50*mult,
                    })

    recent=_cascade_window_frame(one,window_minutes)
    if not recent.empty:
        if direction=="DOWN":
            level=float(recent["Low"].astype(float).min())
            if 0<level<anchor:
                candidates.append({"price":level,"score":45.0,"timeframe":_cascade_liquidity_tf(window_minutes),"source":"recent liquidity low","strength":45.0})
        else:
            level=float(recent["High"].astype(float).max())
            if level>anchor:
                candidates.append({"price":level,"score":45.0,"timeframe":_cascade_liquidity_tf(window_minutes),"source":"recent liquidity high","strength":45.0})

    if not candidates:
        fallback=anchor*(0.985 if direction=="DOWN" else 1.015)
        return fallback,[{"price":fallback,"score":1.0,"timeframe":"fallback","source":"1.5% fallback","strength":1.0}]

    # Prefer the nearest line among reasonably strong candidates, rather than a
    # distant absolute extreme. The 65% score gate keeps "major" context while
    # remaining usable on thin symbols.
    max_score=max(float(x["score"]) for x in candidates)
    viable=[x for x in candidates if float(x["score"])>=max_score*0.65]
    if direction=="DOWN":
        chosen=max(viable,key=lambda x:float(x["price"]))
    else:
        chosen=min(viable,key=lambda x:float(x["price"]))
    return float(chosen["price"]),sorted(candidates,key=lambda x:float(x["score"]),reverse=True)


def _cascade_candidate_leg(index, pivot_index, direction: str) -> str:
    try:
        left=index<=pivot_index
    except Exception:
        left=True
    if str(direction).upper()=="DOWN":
        return "LEFT / LEADING UP" if left else "RIGHT / LEADING DOWN"
    return "LEFT / LEADING DOWN" if left else "RIGHT / LEADING UP"


def _nearest_known_stop_bonus(price: float, flow: str, stops: list[dict], scale: float) -> tuple[float, dict | None]:
    best=None; best_dist=None
    for stop in stops or []:
        if str(stop.get("conversion_flow","")).upper()!=str(flow).upper():
            continue
        level=_num(stop.get("price"),0)
        if level<=0:
            continue
        d=abs(level-price)
        if best_dist is None or d<best_dist:
            best_dist=d; best=stop
    if best is None:
        return 0.0,None
    proximity=math.exp(-best_dist/max(scale,1e-9))
    weight=min(1.0,_num(best.get("weighted_strength"),0)/120.0)
    return float(proximity*(0.55+0.45*weight)),best



def _cascade_nearby_conversion_pressure(
    price: float,
    mtf: dict | None,
    scale: float,
) -> dict:
    """Estimate nearby BUY/SELL conversion pressure from stop/TP stack volume.

    Uses both the multi-timeframe aggregate pressure clusters (which include
    inferred TP/stop stack sources) and weighted stop clusters. Proximity decays
    exponentially so only pressure near the candidate risk/entry area matters.
    """
    mtf=mtf or {}
    scale=max(float(scale),1e-9)
    buy=0.0; sell=0.0; sources=[]
    raw=[]

    for row in mtf.get("aggregate_clusters",[]) or []:
        p=_num(row.get("price"),0)
        if p<=0:
            continue
        prox=math.exp(-abs(p-float(price))/scale)
        bw=max(0.0,_num(row.get("buy_weight"),_num(row.get("buy_pressure"),0)))
        sw=max(0.0,_num(row.get("sell_weight"),_num(row.get("sell_pressure"),0)))
        # Aggregate clusters already include TP/stop pressure sources.
        buy += bw*prox
        sell += sw*prox
        if prox>=0.35:
            sources.extend(list(row.get("sources",[]) or [])[:4])
        raw.append((bw+sw,prox))

    for row in mtf.get("weighted_stop_clusters",[]) or []:
        p=_num(row.get("price"),0)
        if p<=0:
            continue
        prox=math.exp(-abs(p-float(price))/scale)
        # Stops receive extra weight because the user's cascade logic treats
        # forced stop conversion as a direct source of new buyers/sellers.
        bw=max(0.0,_num(row.get("buy_weight"),0))*1.25
        sw=max(0.0,_num(row.get("sell_weight"),0))*1.25
        buy += bw*prox
        sell += sw*prox
        if prox>=0.35:
            sources.extend(list(row.get("sources",[]) or [])[:4])
        raw.append((bw+sw,prox))

    total=buy+sell
    if total<=1e-9:
        return {
            "buy_weight":0.0,"sell_weight":0.0,"total_weight":0.0,
            "buy_share":0.5,"sell_share":0.5,"stall_strength":0.0,
            "stall_bias":"NO LOCAL STACK","sources":[],
        }

    # Relative local intensity: a nearby large cluster approaches 1.0 while a
    # distant/weak cluster contributes less. This avoids hard-coded share counts.
    strongest=max([w for w,_ in raw],default=total)
    local_peak=max([w*prox for w,prox in raw],default=0.0)
    stall_strength=float(np.clip(local_peak/max(strongest,1e-9),0.0,1.0))
    buy_share=buy/total
    sell_share=sell/total
    bias=(
        "BUY STALL / SQUEEZE" if buy_share>=0.58
        else "SELL STALL / FLUSH" if sell_share>=0.58
        else "TWO-WAY STALL"
    )
    return {
        "buy_weight":round(buy,3),"sell_weight":round(sell,3),
        "total_weight":round(total,3),
        "buy_share":float(buy_share),"sell_share":float(sell_share),
        "stall_strength":stall_strength,"stall_bias":bias,
        "sources":list(dict.fromkeys(str(x) for x in sources))[:8],
    }


def _cascade_incentive_context(
    price: float,
    direction: str,
    anchor: float,
    reward: float,
    retrace_33_price: float,
    mtf: dict | None,
    scale: float,
) -> dict:
    """Buy/sell incentive around retrace, support/resistance and stop/TP stalls."""
    direction=str(direction).upper()
    scale=max(float(scale),1e-9)
    retrace_prox=math.exp(-abs(float(price)-float(retrace_33_price))/scale)

    if direction=="DOWN":
        support=float(reward)
        resistance=float(anchor)
    else:
        support=float(anchor)
        resistance=float(reward)

    support_prox=math.exp(-abs(float(price)-support)/scale)
    resistance_prox=math.exp(-abs(float(price)-resistance)/scale)
    stall=_cascade_nearby_conversion_pressure(price,mtf,scale)

    # Baseline support/resistance incentive. Local stop/TP conversion flow then
    # strengthens or weakens the stall. A 33% retrace after a DOWN impulse boosts
    # BUY incentive and suppresses SELL incentive; after an UP impulse it mirrors.
    buy=0.18 + 0.34*support_prox + 0.28*stall["buy_share"]*stall["stall_strength"]
    sell=0.18 + 0.34*resistance_prox + 0.28*stall["sell_share"]*stall["stall_strength"]

    if direction=="DOWN":
        buy += 0.38*retrace_prox
        sell -= 0.24*retrace_prox*(1.0-stall["sell_share"]*stall["stall_strength"])
        # If the retrace itself stalls into concentrated SELL TP/stop pressure,
        # allow the next SHORT leg to regain incentive.
        sell += 0.22*retrace_prox*stall["sell_share"]*stall["stall_strength"]
    else:
        sell += 0.38*retrace_prox
        buy -= 0.24*retrace_prox*(1.0-stall["buy_share"]*stall["stall_strength"])
        buy += 0.22*retrace_prox*stall["buy_share"]*stall["stall_strength"]

    buy=float(np.clip(buy,0.0,1.0))
    sell=float(np.clip(sell,0.0,1.0))
    return {
        "buy_incentive":buy,
        "sell_incentive":sell,
        "retrace_33_proximity":float(retrace_prox),
        "support_proximity":float(support_prox),
        "resistance_proximity":float(resistance_prox),
        "support_price":support,
        "resistance_price":resistance,
        **stall,
    }


def _cascade_risk_percentile(risk: float, ladder: list[float]) -> float:
    if not ladder:
        return 0.0
    ordered=sorted(float(x) for x in ladder)
    if len(ordered)==1:
        return 0.5
    try:
        idx=min(range(len(ordered)),key=lambda i:abs(ordered[i]-float(risk)))
    except Exception:
        idx=0
    return idx/(len(ordered)-1)


def _cascade_stage_incentive_score(
    row: dict,
    side: str,
    direction: str,
    stage_index: int,
    ladder: list[float],
    target_third: int,
) -> tuple[float,float,float,str]:
    """Return (stage score, side incentive, target risk percentile, reason)."""
    side=str(side).upper()
    direction=str(direction).upper()
    incentive=float(row.get("buy_incentive",0.5) if side=="LONG" else row.get("sell_incentive",0.5))
    retrace=float(row.get("retrace_33_proximity",0.0))
    stall_strength=float(row.get("stall_strength",0.0))
    stall_share=float(row.get("buy_share",0.5) if side=="LONG" else row.get("sell_share",0.5))

    # Alternating path logic:
    # DOWN seed: LONG stages are rebound/retrace legs; SHORT stages are continuation
    # or post-stall legs. UP seed mirrors this.
    retrace_side=(direction=="DOWN" and side=="LONG") or (direction=="UP" and side=="SHORT")
    continuation_side=not retrace_side
    if retrace_side:
        incentive += 0.20*retrace
    else:
        # At the 33% retrace, continuation incentive is deliberately suppressed
        # unless stop/TP volume shows a real stall in that side's favor.
        incentive -= 0.16*retrace*(1.0-stall_share*stall_strength)
        incentive += 0.24*retrace*stall_share*stall_strength

    incentive=float(np.clip(incentive,0.0,1.0))

    # Stronger incentive -> upper end of the permitted risk ladder. Weak incentive
    # -> tighter/smaller risk. Never invent a risk; this only changes selection
    # preference among the user's fixed ladder values that already passed 2R logic.
    target_risk_pct=float(np.clip(0.12+0.83*incentive,0.08,0.97))
    risk_pct=_cascade_risk_percentile(float(row.get("risk",0)),ladder)
    risk_fit=math.exp(-abs(risk_pct-target_risk_pct)/0.24)

    third_match=1.0 if int(row.get("third_pct",33))==int(target_third) else 0.78
    base=max(0.0001,float(row.get("score",0.0001)))
    stage_score=base*(0.60+0.95*risk_fit)*(0.72+0.58*incentive)*third_match

    reason=(
        f"{side} incentive {incentive*100:.0f}/100 · "
        f"risk target {target_risk_pct*100:.0f}% of ladder · "
        f"33% retrace proximity {retrace*100:.0f}% · "
        f"{row.get('stall_bias','NO LOCAL STACK')}"
    )
    return float(stage_score),incentive,target_risk_pct,reason


def autofill_stack_cascade_standard(
    ticker: str,
    anchor_price: float,
    anchor_kind: str,
    stage_count: int,
    time_window_value: float = 4.0,
    time_window_unit: str = "Hours",
    time_half_life_value: float | None = None,
    max_risks_per_stage: int = 4,
    risk_ladder: list[float] | None = None,
    current_price: float | None = None,
    base_frame: pd.DataFrame | None = None,
    daily_frame: pd.DataFrame | None = None,
    bins: int = 28,
    calibration_timeframe: str = "5m",
    volatility_normalize_xau: bool = True,
    xau_atr_fraction: float = 0.33,
) -> dict:
    """Standard 33%-liquidity auto-fill for cascade risk assumptions.

    The engine evaluates the user-approved dollar ladder against real recent
    candle Open/Close references. DOWN/flush structures prefer GREEN references
    for SHORT risk above long-stop entries; UP/squeeze structures prefer RED
    references for LONG risk below short-stop entries. Opposite-side candidates
    are also produced so alternating cascade stages can be populated.

    Base candidate score is intentionally recency-heavy:
      55% time decay, 18% liquidity, 15% proximity to 33/66/100 structure,
      12% alignment with an inferred weighted stop.

    V53 then applies side-specific incentive weighting. The fixed risk ladder is
    not changed: stronger LONG/SHORT incentive moves selection toward the upper
    end of that ladder, while weaker incentive favors tighter risks. Incentive
    incorporates the 33% retrace, support/resistance stalls, and nearby weighted
    stop/TP conversion pressure.
    """
    ticker=str(ticker or "").upper().strip()
    anchor=float(anchor_price or 0)
    if anchor<=0:
        raise ValueError("Auto-fill anchor must be greater than zero.")
    stage_count=max(1,int(stage_count))
    unit=str(time_window_unit or "Hours").title()
    factor=60.0 if unit.startswith("Hour") else 1.0
    window_minutes=max(5.0,float(time_window_value)*factor)
    if time_half_life_value is None:
        half_life_minutes=max(5.0,window_minutes*0.25)
    else:
        half_life_minutes=max(1.0,float(time_half_life_value)*factor)
    max_risks=max(1,min(7,int(max_risks_per_stage)))
    base_ladder=sorted(set(float(x) for x in (risk_ladder or CASCADE_STANDARD_RISK_LADDER) if float(x)>0))
    ladder=list(base_ladder)
    risk_normalization={"enabled":False,"scale":1.0,"base_ladder":list(base_ladder),"timeframe":str(calibration_timeframe or "5m")}

    direction="DOWN" if ("DOWNSIDE" in str(anchor_kind).upper() or "FLUSH" in str(anchor_kind).upper()) else "UP"
    if base_frame is None or daily_frame is None:
        one,daily=_download_stack_base_frames(ticker)
    else:
        one=base_frame.copy(); daily=daily_frame.copy()
    if one.empty:
        return {"available":False,"reason":"No recent 1m history is available for cascade auto-fill."}

    if volatility_normalize_xau:
        ladder,risk_normalization=_cascade_effective_risk_ladder(
            ticker,base_ladder,one,calibration_timeframe,target_atr_fraction=xau_atr_fraction
        )
    if not ladder:
        ladder=list(base_ladder)

    spot=_num(current_price,_num(one["Close"].iloc[-1],anchor))
    recent=_cascade_window_frame(one,window_minutes)
    if len(recent)<8:
        recent=one.tail(max(30,min(len(one),240))).copy()
    liquidity_tf=_cascade_liquidity_tf(window_minutes)
    reward,reward_candidates=_cascade_major_reward_line(anchor,direction,one,daily,window_minutes,bins=bins)
    corridor=abs(anchor-reward)
    if corridor<=0:
        corridor=max(anchor*0.01,0.01)
    thirds=[
        {"pct":33,"price":anchor+(reward-anchor)/3.0},
        {"pct":66,"price":anchor+2.0*(reward-anchor)/3.0},
        {"pct":100,"price":reward},
    ]
    # A 33% retracement from the completed impulse/reward back toward the anchor
    # sits at ~67% of the original anchor->reward corridor (the existing 66% line).
    retrace_33_price=reward+0.33*(anchor-reward)
    third_scale=max(min(ladder),corridor/10.0)
    incentive_scale=max(min(ladder)*2.0,corridor/8.0,anchor*0.0015)

    # Major/minor stop context boosts candidate assumptions that overlap existing
    # inferred stop pressure without requiring exact agreement.
    mtf={}
    try:
        mtf=analyze_multitimeframe_stack_conversions(
            ticker,current_price=spot,timeframes=list(STACK_TIMEFRAMES),
            recent_bars=min(480,max(120,len(recent))),bins=bins,
            merge_tolerance=max(0.01,anchor*0.0005),
        )
        known_stops=mtf.get("weighted_stops",[]) if mtf.get("available") else []
    except Exception:
        known_stops=[]

    volume=recent["Volume"].astype(float)
    vol_median=max(float(volume.median()),1.0)
    latest_time=recent.index.max() if isinstance(recent.index,pd.DatetimeIndex) else None
    pivot_index=(
        recent["High"].astype(float).idxmax()
        if direction=="DOWN" else recent["Low"].astype(float).idxmin()
    )

    candidates={"SHORT":[],"LONG":[]}
    for idx,row in recent.iterrows():
        o=_num(row.get("Open"),0); c=_num(row.get("Close"),0)
        if o<=0 or c<=0:
            continue
        candle_color="GREEN" if c>=o else "RED"
        age_minutes=0.0
        if latest_time is not None:
            try: age_minutes=max(0.0,(latest_time-idx).total_seconds()/60.0)
            except Exception: age_minutes=0.0
        time_score=0.5**(age_minutes/max(half_life_minutes,1e-9))
        liquidity_score=min(1.0,max(0.0,_num(row.get("Volume"),0)/vol_median)/3.0)
        leg=_cascade_candidate_leg(idx,pivot_index,direction)

        # Both Open and Close are considered. The color-preferred reference gets
        # a modest boost; Open receives a small extra boost to reflect the user's
        # "risk to the open of nearest candle" example.
        for field,ref in (("Open",o),("Close",c)):
            for side in ("SHORT","LONG"):
                preferred=(side=="SHORT" and candle_color=="GREEN") or (side=="LONG" and candle_color=="RED")
                # Standard mode follows the user's structural convention:
                # SHORT risk references come from GREEN candles; LONG risk
                # references come from RED candles. If a side has no sensible
                # candidate after all filters, the explicit fallback block below
                # is used rather than silently borrowing the opposite candle color.
                if not preferred:
                    continue
                color_mult=1.0
                field_mult=1.06 if field=="Open" else 1.0

                for risk in ladder:
                    if side=="SHORT":
                        assumed_entry=ref-risk
                        risk_line=ref
                        target=assumed_entry-2.0*risk
                        reward_rr=(assumed_entry-reward)/risk if risk>0 else -999
                        # Short reward cannot logically run through the nearest
                        # major support/reward line.
                        sensible=(assumed_entry>reward and target>=reward-1e-9 and reward_rr>=1.5)
                        stop_flow="SELL"  # long stops feeding short entries
                    else:
                        assumed_entry=ref+risk
                        risk_line=ref
                        target=assumed_entry+2.0*risk
                        reward_rr=(reward-assumed_entry)/risk if risk>0 else -999
                        sensible=(assumed_entry<reward and target<=reward+1e-9 and reward_rr>=1.5)
                        stop_flow="BUY"  # short stops feeding long entries

                    # On a DOWN seed, shorts are evaluated against the downward
                    # reward corridor. Long risks still matter, but their "major
                    # reward" is the anchor/reclaim side. Vice versa for UP.
                    side_reward=reward
                    if direction=="DOWN" and side=="LONG":
                        side_reward=anchor
                        reward_rr=(side_reward-assumed_entry)/risk
                        target=assumed_entry+2.0*risk
                        sensible=(assumed_entry<side_reward and target<=side_reward+1e-9 and reward_rr>=1.5)
                    elif direction=="UP" and side=="SHORT":
                        side_reward=anchor
                        reward_rr=(assumed_entry-side_reward)/risk
                        target=assumed_entry-2.0*risk
                        sensible=(assumed_entry>side_reward and target>=side_reward-1e-9 and reward_rr>=1.5)

                    if not sensible or assumed_entry<=0:
                        continue

                    nearest_third=min(thirds,key=lambda t:abs(float(t["price"])-assumed_entry))
                    third_dist=abs(float(nearest_third["price"])-assumed_entry)
                    third_score=math.exp(-third_dist/max(third_scale,1e-9))
                    stop_bonus,known_stop=_nearest_known_stop_bonus(
                        assumed_entry,stop_flow,known_stops,max(risk,third_scale*0.5)
                    )
                    incentive_ctx=_cascade_incentive_context(
                        assumed_entry,direction,anchor,reward,retrace_33_price,
                        mtf,incentive_scale,
                    )
                    score=(
                        0.55*time_score+
                        0.18*liquidity_score+
                        0.15*third_score+
                        0.12*stop_bonus
                    )*color_mult*field_mult

                    candidates[side].append({
                        "side":side,"risk":risk,"score":float(score),
                        "reference_price":ref,"reference_field":field,
                        "candle_color":candle_color,"timestamp":str(idx),
                        "age_minutes":age_minutes,"time_weight":time_score,
                        "liquidity_score":liquidity_score,"leg":leg,
                        "assumed_entry":assumed_entry,"risk_line":risk_line,
                        "target_2r":target,"reward_line":side_reward,
                        "reward_rr":reward_rr,
                        "third_pct":int(nearest_third["pct"]),
                        "third_price":float(nearest_third["price"]),
                        "third_distance":third_dist,
                        "known_stop_price":None if known_stop is None else _num(known_stop.get("price"),0),
                        "known_stop_weight":None if known_stop is None else _num(known_stop.get("weighted_strength"),0),
                        "buy_incentive":incentive_ctx.get("buy_incentive"),
                        "sell_incentive":incentive_ctx.get("sell_incentive"),
                        "retrace_33_proximity":incentive_ctx.get("retrace_33_proximity"),
                        "support_proximity":incentive_ctx.get("support_proximity"),
                        "resistance_proximity":incentive_ctx.get("resistance_proximity"),
                        "stall_strength":incentive_ctx.get("stall_strength"),
                        "stall_bias":incentive_ctx.get("stall_bias"),
                        "stall_buy_share":incentive_ctx.get("buy_share"),
                        "stall_sell_share":incentive_ctx.get("sell_share"),
                        "stall_buy_weight":incentive_ctx.get("buy_weight"),
                        "stall_sell_weight":incentive_ctx.get("sell_weight"),
                        "stall_sources":incentive_ctx.get("sources",[]),
                    })

    # Keep the strongest candle/reference instance for each side+risk+third.
    ranked={}
    for side,rows in candidates.items():
        best={}
        for row in rows:
            key=(round(float(row["risk"]),6),int(row["third_pct"]))
            if key not in best or float(row["score"])>float(best[key]["score"]):
                best[key]=row
        ranked[side]=sorted(best.values(),key=lambda r:float(r["score"]),reverse=True)

    # If strict 2R-to-major-line filtering is too restrictive for one side,
    # fall back to smaller ladder values. This keeps the auto-fill usable but
    # clearly marks the fallback source.
    for side in ("SHORT","LONG"):
        if ranked[side]:
            continue
        fallback=[x for x in ladder if x<=max(corridor/4.0,min(ladder)*2)]
        ranked[side]=[
            {
                "side":side,"risk":r,"score":0.01,"reference_price":anchor,
                "reference_field":"Fallback","candle_color":"—","timestamp":"—",
                "age_minutes":0,"time_weight":0,"liquidity_score":0,"leg":"FALLBACK",
                "assumed_entry":anchor,"risk_line":anchor,"target_2r":None,
                "reward_line":reward,"reward_rr":None,"third_pct":33,
                "third_price":thirds[0]["price"],"third_distance":None,
                "known_stop_price":None,"known_stop_weight":None,
                "buy_incentive":0.35 if side=="LONG" else 0.25,
                "sell_incentive":0.35 if side=="SHORT" else 0.25,
                "retrace_33_proximity":0.0,"support_proximity":0.0,"resistance_proximity":0.0,
                "stall_strength":0.0,"stall_bias":"FALLBACK / NO LOCAL STACK",
                "stall_buy_share":0.5,"stall_sell_share":0.5,
                "stall_buy_weight":0.0,"stall_sell_weight":0.0,"stall_sources":[],
            } for r in fallback[:max_risks]
        ]

    stage_specs=[]
    stage_explanations=[]
    first_side="SHORT" if direction=="DOWN" else "LONG"
    side=first_side
    for stage_i in range(1,stage_count+1):
        target_third=[33,66,100][(stage_i-1)%3]
        pool=ranked.get(side,[])
        stage_ranked=[]
        for row in pool:
            stage_score,side_incentive,target_risk_pct,incentive_reason=_cascade_stage_incentive_score(
                row,side,direction,stage_i,ladder,target_third
            )
            enriched=dict(row)
            enriched["stage_score"]=stage_score
            enriched["side_incentive"]=side_incentive
            enriched["target_risk_percentile"]=target_risk_pct
            enriched["incentive_reason"]=incentive_reason
            stage_ranked.append(enriched)

        # Incentive-weighted score replaces the old hard "third first" sort.
        # Structural-third fit still matters, but a strong retrace/stall signal can
        # move a sensible upper-ladder risk ahead of a lower-risk candidate.
        ordered=sorted(stage_ranked,key=lambda r:float(r.get("stage_score",0)),reverse=True)
        selected=[]; seen=set()
        for row in ordered:
            risk=round(float(row["risk"]),6)
            if risk in seen:
                continue
            seen.add(risk); selected.append(row)
            if len(selected)>=max_risks:
                break
        risks=[float(x["risk"]) for x in selected]
        if not risks:
            risks=[ladder[0]]
        avg_incentive=float(np.mean([float(x.get("side_incentive",0.5)) for x in selected])) if selected else 0.5
        avg_target_risk=float(np.mean([float(x.get("target_risk_percentile",0.5)) for x in selected])) if selected else 0.5
        stage_specs.append({
            "side":side,"risk_values":risks,"risk_mode":"ABSOLUTE",
            "target_third_pct":target_third,
            "side_incentive_score":round(avg_incentive*100,1),
            "target_risk_ladder_pct":round(avg_target_risk*100,1),
            "retrace_33_price":round(float(retrace_33_price),4),
        })
        stage_explanations.append({
            "stage":stage_i,"side":side,"target_third_pct":target_third,
            "risk_values":risks,
            "side_incentive_score":round(avg_incentive*100,1),
            "target_risk_ladder_pct":round(avg_target_risk*100,1),
            "retrace_33_price":round(float(retrace_33_price),4),
            "references":[{
                "risk":x["risk"],"score":round(float(x["score"]),4),
                "stage_score":round(float(x.get("stage_score",x["score"])),4),
                "side_incentive":round(float(x.get("side_incentive",0.5))*100,1),
                "target_risk_ladder_pct":round(float(x.get("target_risk_percentile",0.5))*100,1),
                "incentive_reason":x.get("incentive_reason"),
                "candle":f"{x['candle_color']} {x['reference_field']}",
                "reference_price":round(float(x["reference_price"]),4),
                "assumed_entry":round(float(x["assumed_entry"]),4),
                "target_2r":None if x["target_2r"] is None else round(float(x["target_2r"]),4),
                "reward_line":round(float(x["reward_line"]),4),
                "reward_rr":None if x["reward_rr"] is None else round(float(x["reward_rr"]),2),
                "third_pct":x["third_pct"],"third_price":round(float(x["third_price"]),4),
                "age_minutes":round(float(x["age_minutes"]),1),"leg":x["leg"],
                "timestamp":x["timestamp"],
                "retrace_33_proximity_pct":round(float(x.get("retrace_33_proximity",0))*100,1),
                "stall_bias":x.get("stall_bias"),
                "stall_strength_pct":round(float(x.get("stall_strength",0))*100,1),
                "stall_buy_share_pct":round(float(x.get("stall_buy_share",0.5))*100,1),
                "stall_sell_share_pct":round(float(x.get("stall_sell_share",0.5))*100,1),
                "stall_buy_weight":round(float(x.get("stall_buy_weight",0)),2),
                "stall_sell_weight":round(float(x.get("stall_sell_weight",0)),2),
                "stall_sources":" · ".join(str(s) for s in (x.get("stall_sources") or [])[:5]),
            } for x in selected],
        })
        side="LONG" if side=="SHORT" else "SHORT"

    return {
        "available":True,"ticker":ticker,"anchor_price":anchor,
        "anchor_kind":str(anchor_kind),"direction":direction,
        "liquidity_timeframe":liquidity_tf,
        "time_window_minutes":window_minutes,
        "time_half_life_minutes":half_life_minutes,
        "risk_ladder":ladder,"base_risk_ladder":base_ladder,"risk_normalization":risk_normalization,
        "calibration_timeframe":str(calibration_timeframe or "5m"),
        "xau_atr_fraction":float(np.clip(float(xau_atr_fraction or 0.33),0.10,1.00)),"max_risks_per_stage":max_risks,
        "major_reward_line":round(float(reward),4),
        "major_reward_candidates":reward_candidates[:12],
        "third_levels":[{"pct":x["pct"],"price":round(float(x["price"]),4)} for x in thirds],
        "retrace_33_price":round(float(retrace_33_price),4),
        "stage_specs":stage_specs,"stage_explanations":stage_explanations,
        "ranked_short_candidates":ranked["SHORT"][:20],
        "ranked_long_candidates":ranked["LONG"][:20],
        "method_note":(
            "Standard 33% Liquidity auto-fill preserves the user's fixed dollar ladder as its base shape. "
            f"For XAUUSD only, absolute-dollar calculations can volatility-normalize that shape so its median risk is about {100*float(np.clip(float(xau_atr_fraction or 0.33),0.10,1.00)):.0f}% of recent ATR on the selected prediction timeframe; saved base values are not silently rewritten. "
            "It scores recent candle Open/Close references with heavy exponential time decay, relative volume, "
            "proximity to 33%/66%/100% of the stack-to-major-reward corridor, and alignment with inferred weighted stops. "
            "DOWN structures prefer GREEN references for SHORT risk and UP structures prefer RED references for LONG risk. "
            "A risk is retained only when its modeled 2R remains sensible relative to the nearest structural reward line. "
            "V53 then weights LONG/SHORT incentive: approaching the 33% retrace after a DOWN impulse increases BUY incentive and suppresses SELL incentive "
            "(mirrored after an UP impulse), while a stall at support/resistance can restore the opposite side when nearby TP/stop conversion volume supports it. "
            "Higher side incentive biases selection toward the upper end of the effective risk ladder; weaker incentive favors tighter risks. "
            "All 2R/reward filters still apply and the normalization metadata is returned for audit."
        ),
    }


def _weighted_entry_center(entries: list[dict], fallback: float) -> float:
    if not entries:
        return float(fallback)
    prices=[]; weights=[]
    for row in entries:
        try:
            p=float(row.get("price",fallback)); w=max(float(row.get("weight",1.0)),0.0)
        except Exception:
            continue
        if p>0 and np.isfinite(p):
            prices.append(p); weights.append(max(w,1e-12))
    if not prices:
        return float(fallback)
    return float(np.average(prices,weights=weights))


def _compress_stage_entries(entries: list[dict], max_entries: int, tolerance: float, stage_index: int) -> tuple[list[dict], int]:
    """Compress very large branch sets while preserving weighted price/flow mass."""
    max_entries=max(1,int(max_entries))
    if len(entries)<=max_entries:
        return entries,0
    rows=sorted(entries,key=lambda x:float(x.get("price",0)))
    # First merge by display tolerance.
    buckets=[]
    for row in rows:
        p=float(row.get("price",0))
        if not buckets or abs(p-float(buckets[-1]["center"]))>max(float(tolerance),1e-9):
            buckets.append({"center":p,"items":[row]})
        else:
            b=buckets[-1]; b["items"].append(row)
            ws=[max(float(x.get("weight",1.0)),1e-12) for x in b["items"]]
            b["center"]=float(np.average([float(x.get("price",0)) for x in b["items"]],weights=ws))

    merged=[]
    for bi,b in enumerate(buckets,1):
        items=b["items"]; weight=sum(max(float(x.get("weight",1.0)),0.0) for x in items)
        merged.append({
            "price":float(b["center"]),"weight":weight,
            "path_id":f"C{stage_index}.{bi}","parent_path_id":None,
            "source":f"COMPRESSED {len(items)} PATHS",
            "scope":"MIXED","timeframe":"MIXED","trigger":"PATH COMPRESSION",
            "compressed_from":len(items),
        })
    if len(merged)<=max_entries:
        return merged,len(entries)-len(merged)

    # If tolerance clustering still leaves too many rows, group contiguous sorted
    # buckets into weighted chunks so later stages can continue indefinitely.
    chunked=[]
    chunk_size=int(math.ceil(len(merged)/max_entries))
    for ci in range(0,len(merged),chunk_size):
        chunk=merged[ci:ci+chunk_size]
        ws=[max(float(x.get("weight",1.0)),1e-12) for x in chunk]
        total=sum(ws)
        center=float(np.average([float(x["price"]) for x in chunk],weights=ws))
        chunked.append({
            "price":center,"weight":total,
            "path_id":f"Q{stage_index}.{len(chunked)+1}","parent_path_id":None,
            "source":f"COMPRESSED {sum(int(x.get('compressed_from',1)) for x in chunk)} PATHS",
            "scope":"MIXED","timeframe":"MIXED","trigger":"PATH COMPRESSION",
            "compressed_from":sum(int(x.get("compressed_from",1)) for x in chunk),
        })
    return chunked, len(entries)-len(chunked)


def _cluster_path_events(events: list[dict], tolerance: float) -> list[dict]:
    if not events:
        return []
    tol=max(float(tolerance),1e-9)
    ordered=sorted(events,key=lambda x:float(x["price"]))
    buckets=[]
    for event in ordered:
        p=float(event["price"])
        if not buckets or abs(p-float(buckets[-1]["center"]))>tol:
            buckets.append({"center":p,"events":[event]})
        else:
            b=buckets[-1]; b["events"].append(event)
            ws=[max(float(x.get("weight",1.0)),1e-12) for x in b["events"]]
            b["center"]=float(np.average([float(x["price"]) for x in b["events"]],weights=ws))
    out=[]
    for b in buckets:
        ev=b["events"]
        buy=sum(float(x.get("weight",0)) for x in ev if x.get("conversion_flow")=="BUY")
        sell=sum(float(x.get("weight",0)) for x in ev if x.get("conversion_flow")=="SELL")
        out.append({
            "center":float(b["center"]),
            "low":min(float(x["price"]) for x in ev),
            "high":max(float(x["price"]) for x in ev),
            "weighted_strength":buy+sell,
            "buy_weight":buy,"sell_weight":sell,
            "stack_count":len(ev),"events":ev,
        })
    return out


def _initial_cascade_direction(anchor_kind: str, stages: list[dict], path_mode: str) -> str:
    mode=str(path_mode or "AUTO").upper()
    if mode in ("UP","DOWN"):
        return mode
    kind=str(anchor_kind or "").upper()
    if "DOWNSIDE" in kind or "FLUSH" in kind:
        return "DOWN"
    if "UPSIDE" in kind or "SQUEEZE" in kind:
        return "UP"
    first=str((stages[0] if stages else {}).get("side","SHORT")).upper()
    return "DOWN" if first=="SHORT" else "UP"


def simulate_stack_conversion_cascade(
    anchor_price: float,
    anchor_kind: str,
    stages: list[dict],
    merge_tolerance: float = 0.01,
    rr_multiple: float = 2.0,
    max_paths: int = 5000,
    external_seeds: list[dict] | None = None,
    path_mode: str = "AUTO",
    reversal_threshold: float = 0.60,
    max_audit_rows: int = 50000,
    continuation_reserve_factor: float = 0.35,
    min_reversal_cluster_share: float = 0.10,
    sequential_confirmation: bool = True,
) -> dict:
    """Path-aware staged stop/TP conversion cascade.

    The current simulated price direction decides which event each cohort can hit:
      DOWN: LONG stop -> SELL, SHORT TP -> BUY
      UP:   SHORT stop -> BUY, LONG TP -> SELL

    The highest-weight reachable conversion cluster is the stage's "most stack"
    destination. Every stop/TP crossed on the way converts into a weighted seed for
    the next matching participant side. Counter-flow concentration can reverse the
    next stage direction and creates a model wick on the synthetic candle.
    """
    anchor=float(anchor_price or 0.0)
    if not np.isfinite(anchor) or anchor<=0:
        raise ValueError("Anchor price must be greater than zero.")
    rr=float(rr_multiple or 2.0)
    if not np.isfinite(rr) or rr<=0:
        raise ValueError("R multiple must be positive.")
    if len(stages)<1:
        raise ValueError("Choose at least one conversion stage.")

    tolerance=max(float(merge_tolerance or 0.0),1e-6)
    reversal_threshold=float(np.clip(float(reversal_threshold or 0.60),0.05,0.95))
    continuation_reserve_factor=float(np.clip(float(continuation_reserve_factor),0.0,1.5))
    min_reversal_cluster_share=float(np.clip(float(min_reversal_cluster_share),0.0,1.0))
    sequential_confirmation=bool(sequential_confirmation)
    max_paths=max(50,int(max_paths))
    max_audit_rows=max(1000,int(max_audit_rows))

    current_direction=_initial_cascade_direction(anchor_kind,stages,path_mode)
    current_entries=[{
        "price":anchor,"path_id":"A","parent_path_id":None,"weight":1.0,
        "source":"PRIMARY ANCHOR","scope":"ANCHOR","timeframe":"ANCHOR","trigger":"ANCHOR",
    }]
    pending_external=[]
    for seed_i,seed in enumerate(external_seeds or [],1):
        try:
            price=float(seed.get("price",0)); weight=max(float(seed.get("weight",1)),0.0)
        except Exception:
            continue
        next_side=str(seed.get("next_side","")).upper()
        if price>0 and weight>0 and next_side in ("LONG","SHORT"):
            pending_external.append({
                "price":price,"weight":weight,"next_side":next_side,
                "path_id":f"X{seed_i}","parent_path_id":None,
                "source":str(seed.get("source","WEIGHTED STOP HIT")),
                "scope":seed.get("scope"),"timeframe":seed.get("timeframe"),"trigger":seed.get("trigger"),
            })

    stage_summaries=[]
    all_cohorts=[]
    all_tp_points=[]
    all_stop_points=[]
    resolved_points=[]
    simulated_candles=[]
    compression_events=[]
    audit_truncated=False
    previous_close=anchor
    active_cohorts=[]

    for stage_index,spec in enumerate(stages,1):
        side=str(spec.get("side") or ("SHORT" if stage_index%2 else "LONG")).upper().strip()
        if side not in ("LONG","SHORT"):
            raise ValueError(f"Stage {stage_index}: side must be LONG or SHORT.")

        raw_risks=spec.get("risk_values") or []
        risks=[]
        for value in raw_risks:
            try:r=float(value)
            except Exception:continue
            if np.isfinite(r) and r>0 and r not in risks:
                risks.append(r)
        risks=sorted(risks)
        if not risks:
            raise ValueError(f"Stage {stage_index}: enter at least one positive risk value.")
        risk_mode=str(spec.get("risk_mode","ABSOLUTE")).upper()

        stage_entries=[]
        carry_forward=[]
        for seed in list(current_entries):
            # Primary anchor is allowed into stage 1. Later conversion seeds only
            # enter a stage whose participant side matches their forced conversion.
            if (stage_index==1 and seed.get("source")=="PRIMARY ANCHOR") or seed.get("next_side") in (None,side):
                stage_entries.append(seed)
            else:
                carry_forward.append(seed)
        for seed in pending_external:
            if seed.get("next_side")==side:
                stage_entries.append(seed)
            else:
                carry_forward.append(seed)
        pending_external=carry_forward

        # Keep each stage calculable even after many repeated risk branches.
        allowed_entries=max(1,max_paths//max(len(risks),1))
        stage_entries,compressed_count=_compress_stage_entries(
            stage_entries,allowed_entries,tolerance,stage_index
        )
        if compressed_count>0:
            compression_events.append({
                "stage":stage_index,"compressed_paths":compressed_count,
                "entries_after":len(stage_entries),
            })

        cohorts=[]; tp_points=[]; stop_points=[]
        stage_total_weight=sum(max(float(x.get("weight",1.0)),0.0) for x in stage_entries)

        for entry_row in stage_entries:
            entry=float(entry_row["price"])
            parent_path=str(entry_row["path_id"])
            parent_weight=max(float(entry_row.get("weight",1.0)),0.0)
            branch_weight=parent_weight/max(len(risks),1)
            for risk_index,risk_input in enumerate(risks,1):
                risk_abs=entry*risk_input/100.0 if risk_mode=="PERCENT" else risk_input
                if risk_abs<=0: continue

                if side=="SHORT":
                    stop=entry+risk_abs; tp=entry-rr*risk_abs
                    stop_flow="BUY"; tp_flow="BUY"; tp_next="LONG"; stop_next="LONG"
                else:
                    stop=entry-risk_abs; tp=entry+rr*risk_abs
                    stop_flow="SELL"; tp_flow="SELL"; tp_next="SHORT"; stop_next="SHORT"

                valid=stop>0 and tp>0
                path_id=f"{parent_path}.{stage_index}.{risk_index}"
                cohort={
                    "stage":stage_index,"side":side,"entry":entry,
                    "risk_input":risk_input,"risk_mode":risk_mode,"risk_distance":risk_abs,
                    "stop":stop if stop>0 else None,"target_2r":tp if tp>0 else None,
                    "rr_multiple":rr,"stop_conversion_flow":stop_flow,
                    "tp_conversion_flow":tp_flow,"next_side":tp_next,
                    "path_id":path_id,"parent_path_id":parent_path,
                    "weight":branch_weight,"entry_source":entry_row.get("source","PRIOR CONVERSION"),
                    "entry_scope":entry_row.get("scope"),"entry_timeframe":entry_row.get("timeframe"),
                    "entry_trigger":entry_row.get("trigger"),"valid":valid,
                    "resolution":"UNRESOLVED",
                }
                cohorts.append(cohort)
                if len(all_cohorts)<max_audit_rows:
                    all_cohorts.append(cohort)
                else:
                    audit_truncated=True

                if stop>0:
                    sp={
                        "stage":stage_index,"side":side,"price":stop,
                        "conversion_flow":stop_flow,"conversion_type":"STOP",
                        "next_side":stop_next,"path_id":path_id,"weight":branch_weight,
                        "cohort":cohort,
                    }
                    stop_points.append(sp); all_stop_points.append({k:v for k,v in sp.items() if k!="cohort"})
                if tp>0:
                    tp_row={
                        "stage":stage_index,"side":side,"price":tp,
                        "conversion_flow":tp_flow,"conversion_type":"2R TP",
                        "next_side":tp_next,"path_id":path_id,"weight":branch_weight,
                        "cohort":cohort,
                    }
                    tp_points.append(tp_row); all_tp_points.append({k:v for k,v in tp_row.items() if k!="cohort"})

                active_cohorts.append(cohort)

        # Re-evaluate every still-open participant from every prior stage. This is
        # what allows a forced buyer's new stop, for example, to be hit several
        # stages later if the larger stack continues downward.
        candidate_events=[]
        for cohort in active_cohorts:
            if cohort.get("resolution")!="UNRESOLVED":
                continue
            cside=str(cohort.get("side","")).upper()
            if current_direction=="DOWN":
                event_type="STOP" if cside=="LONG" else "2R TP"
            else:
                event_type="STOP" if cside=="SHORT" else "2R TP"
            price=cohort.get("stop") if event_type=="STOP" else cohort.get("target_2r")
            if price is None or float(price)<=0:
                continue
            flow=cohort.get("stop_conversion_flow") if event_type=="STOP" else cohort.get("tp_conversion_flow")
            candidate_events.append({
                "stage":int(cohort.get("stage",stage_index)),
                "resolved_on_stage":stage_index,
                "side":cside,
                "price":float(price),
                "conversion_flow":flow,
                "conversion_type":event_type,
                "next_side":"LONG" if flow=="BUY" else "SHORT",
                "path_id":cohort.get("path_id"),
                "weight":float(cohort.get("weight",0)),
                "cohort":cohort,
            })

        if not candidate_events:
            break

        stage_open=float(previous_close)
        directional=[]
        for ev in candidate_events:
            price=float(ev["price"])
            if current_direction=="DOWN" and price<=stage_open+tolerance:
                directional.append(ev)
            elif current_direction=="UP" and price>=stage_open-tolerance:
                directional.append(ev)

        # If entries are dispersed and no event is strictly beyond the prior close,
        # fall back to all candidate events so the stage still resolves visibly.
        if not directional:
            directional=candidate_events[:]

        event_clusters=_cluster_path_events(directional,tolerance)
        if not event_clusters:
            break

        # V57 predictive path confirmation: price cannot teleport to a farther
        # heavy stack.  Walk reachable clusters in price order and allow the
        # first sufficiently dominant counter-flow cluster to stop/reverse the
        # path.  Still-unresolved cohorts contribute a continuation reserve, so
        # a tiny all-BUY/all-SELL conversion cannot claim a 100% reversal merely
        # because no opposite conversion happened at that exact level.
        strict_directional=bool(directional) and any(
            (current_direction=="DOWN" and float(ev["price"])<=stage_open+tolerance) or
            (current_direction=="UP" and float(ev["price"])>=stage_open-tolerance)
            for ev in directional
        )
        ordered_clusters=sorted(
            event_clusters,
            key=lambda c:float(c["center"]),
            reverse=(current_direction=="DOWN"),
        )
        total_directional_weight=max(sum(float(c.get("weighted_strength",0)) for c in ordered_clusters),1e-12)
        cumulative_buy=0.0; cumulative_sell=0.0
        confirmed_cluster=None; confirmed_preview=None
        if sequential_confirmation and strict_directional:
            for c in ordered_clusters:
                local_buy=float(c.get("buy_weight",0)); local_sell=float(c.get("sell_weight",0))
                cumulative_buy+=local_buy; cumulative_sell+=local_sell
                consumed=cumulative_buy+cumulative_sell
                reserve=max(total_directional_weight-consumed,0.0)*continuation_reserve_factor
                if current_direction=="DOWN":
                    counter_preview=cumulative_buy; reinforce_preview=cumulative_sell
                    local_counter=local_buy; local_reinforce=local_sell
                else:
                    counter_preview=cumulative_sell; reinforce_preview=cumulative_buy
                    local_counter=local_sell; local_reinforce=local_buy
                ratio_preview=counter_preview/max(counter_preview+reinforce_preview+reserve,1e-12)
                cluster_share=float(c.get("weighted_strength",0))/total_directional_weight
                if (
                    counter_preview>reinforce_preview+reserve
                    and ratio_preview>=reversal_threshold
                    and local_counter>local_reinforce
                    and cluster_share>=min_reversal_cluster_share
                ):
                    confirmed_cluster=c
                    confirmed_preview={
                        "counter_ratio":ratio_preview,"reserve":reserve,"cluster_share":cluster_share,
                        "local_counter_ratio":local_counter/max(local_counter+local_reinforce,1e-12),
                    }
                    break

        # When no early reversal is confirmed, retain the user's "most stack"
        # destination rule.  Ties still prefer the closer conversion.
        dominant=confirmed_cluster or sorted(
            event_clusters,
            key=lambda c:(-float(c["weighted_strength"]),abs(float(c["center"])-stage_open))
        )[0]
        endpoint=float(dominant["center"])

        if current_direction=="DOWN":
            lo_bound=min(stage_open,endpoint)+tolerance
            hi_bound=max(stage_open,endpoint)+tolerance
            crossed=[ev for ev in directional if float(ev["price"])<=stage_open+tolerance and float(ev["price"])>=endpoint-tolerance]
        else:
            crossed=[ev for ev in directional if float(ev["price"])>=stage_open-tolerance and float(ev["price"])<=endpoint+tolerance]
        if not crossed:
            crossed=list(dominant["events"])

        next_entries=[]; hit_buy=0.0; hit_sell=0.0
        hit_tp=[]; hit_stop=[]
        hit_path_ids=set()
        for ev in crossed:
            weight=max(float(ev.get("weight",0)),0.0)
            if ev.get("conversion_flow")=="BUY": hit_buy+=weight
            else: hit_sell+=weight
            hit_path_ids.add(ev.get("path_id"))
            cohort=ev.get("cohort")
            if cohort is not None:
                cohort["resolution"]=ev.get("conversion_type")
                cohort["resolution_price"]=float(ev["price"])
                cohort["resolution_flow"]=ev.get("conversion_flow")
            clean={k:v for k,v in ev.items() if k!="cohort"}
            resolved_points.append(clean)
            if ev.get("conversion_type")=="STOP": hit_stop.append(clean)
            else: hit_tp.append(clean)
            next_entries.append({
                "price":float(ev["price"]),"weight":weight,
                "next_side":ev.get("next_side"),
                "path_id":str(ev.get("path_id")),"parent_path_id":str(ev.get("path_id")),
                "conversion_flow":ev.get("conversion_flow"),
                "source":f"STAGE {stage_index} {ev.get('side')} {ev.get('conversion_type')}",
                "scope":"CASCADE","timeframe":f"STAGE {stage_index}",
                "trigger":"PATH HIT",
            })

        # Carry every forced conversion forward with its required participant side.
        # The next configured stage consumes only matching LONG/SHORT seeds.
        next_side_name=(
            str(stages[stage_index].get("side")).upper()
            if stage_index < len(stages) and stages[stage_index].get("side")
            else ("LONG" if side=="SHORT" else "SHORT")
        )
        current_entries=next_entries

        total_hit=hit_buy+hit_sell
        if current_direction=="DOWN":
            counter=hit_buy; reinforce=hit_sell
        else:
            counter=hit_sell; reinforce=hit_buy
        remaining_directional=max(total_directional_weight-total_hit,0.0)
        continuation_reserve=remaining_directional*continuation_reserve_factor if sequential_confirmation else 0.0
        counter_ratio=counter/max(total_hit+continuation_reserve,1e-12)
        endpoint_weight=float(dominant.get("weighted_strength",0))
        endpoint_cluster_share=endpoint_weight/max(total_directional_weight,1e-12)
        local_buy=float(dominant.get("buy_weight",0)); local_sell=float(dominant.get("sell_weight",0))
        if current_direction=="DOWN":
            local_counter=local_buy; local_reinforce=local_sell
        else:
            local_counter=local_sell; local_reinforce=local_buy
        local_counter_ratio=local_counter/max(local_counter+local_reinforce,1e-12)
        if sequential_confirmation:
            reverse=bool(
                counter>reinforce+continuation_reserve
                and counter_ratio>=reversal_threshold
                and local_counter>local_reinforce
                and endpoint_cluster_share>=min_reversal_cluster_share
            )
        else:
            reverse=bool(counter>reinforce and counter_ratio>=reversal_threshold)
        reversal_confidence=float(np.clip(
            0.55*counter_ratio+0.25*local_counter_ratio+0.20*min(1.0,endpoint_cluster_share*2.0),0.0,1.0
        ))

        move=abs(endpoint-stage_open)
        if move<1e-9:
            move=max(anchor*0.0002,tolerance)
        if counter>reinforce:
            retrace=min(0.70,0.10+0.55*counter_ratio)
        else:
            retrace=min(0.20,0.04+0.12*(reinforce/max(total_hit,1e-12)))

        if current_direction=="DOWN":
            low=min(stage_open,endpoint)
            high=stage_open
            close=low+move*retrace
            # Reinforcing SELL stops can push a slight extension; BUY TP/stop
            # conversions create the visible lower wick by closing off the low.
            if reinforce>counter:
                low=max(0.000001,low-move*min(0.18,0.04+0.10*reinforce/max(total_hit,1e-12)))
        else:
            high=max(stage_open,endpoint)
            low=stage_open
            close=high-move*retrace
            if reinforce>counter:
                high=high+move*min(0.18,0.04+0.10*reinforce/max(total_hit,1e-12))

        open_price=stage_open
        close=float(max(close,0.000001)); high=float(max(high,open_price,close)); low=float(min(low,open_price,close))
        candle_color="GREEN" if close>=open_price else "RED"
        wick_kind=(
            "BUY-CONVERSION LOWER WICK" if current_direction=="DOWN" and counter>reinforce
            else "SELL-CONVERSION UPPER WICK" if current_direction=="UP" and counter>reinforce
            else "CONTINUATION / SMALL WICK"
        )
        simulated_candles.append({
            "stage":stage_index,"open":round(open_price,6),"high":round(high,6),
            "low":round(low,6),"close":round(close,6),"color":candle_color,
            "path_direction":current_direction,"next_direction":"UP" if (current_direction=="DOWN" and reverse) else "DOWN" if (current_direction=="UP" and reverse) else current_direction,
            "dominant_event_price":round(endpoint,6),
            "dominant_event_weight":round(float(dominant["weighted_strength"]),4),
            "buy_conversion_weight":round(hit_buy,4),"sell_conversion_weight":round(hit_sell,4),
            "counterflow_ratio":round(counter_ratio,4),"local_counterflow_ratio":round(local_counter_ratio,4),
            "continuation_reserve_weight":round(continuation_reserve,4),
            "endpoint_cluster_share":round(endpoint_cluster_share,4),
            "reversal_confidence":round(reversal_confidence,4),"reversal":reverse,
            "wick_reason":wick_kind,
            "tp_hits":len(hit_tp),"stop_hits":len(hit_stop),
        })

        all_prices=[float(x["price"]) for x in crossed]
        stage_summaries.append({
            "stage":stage_index,"side":side,"path_direction":current_direction,
            "next_direction":"UP" if (current_direction=="DOWN" and reverse) else "DOWN" if (current_direction=="UP" and reverse) else current_direction,
            "entry_count":len(stage_entries),"risk_values":risks,"risk_mode":risk_mode,
            "cohort_count":len(cohorts),"active_before_resolution":sum(1 for c in active_cohorts if c.get("resolution")=="UNRESOLVED")+len(crossed),
            "resolved_count":len(crossed),
            "tp_hits":len(hit_tp),"stop_hits":len(hit_stop),
            "buy_conversion_weight":round(hit_buy,4),"sell_conversion_weight":round(hit_sell,4),
            "counterflow_ratio":round(counter_ratio,4),"local_counterflow_ratio":round(local_counter_ratio,4),
            "continuation_reserve_weight":round(continuation_reserve,4),
            "endpoint_cluster_share":round(endpoint_cluster_share,4),
            "reversal_confidence":round(reversal_confidence,4),"reversal":reverse,
            "dominant_price":round(endpoint,6),"dominant_weight":round(float(dominant["weighted_strength"]),4),
            "event_low":min(all_prices) if all_prices else None,
            "event_high":max(all_prices) if all_prices else None,
            "next_side":next_side_name,
            "compressed_entries":compressed_count,
        })

        previous_close=close
        if reverse:
            current_direction="UP" if current_direction=="DOWN" else "DOWN"
        # Continue through all requested stages while there are unresolved cohorts
        # or pending conversions. A later path reversal can hit an older stop/TP.
        if not current_entries and not pending_external and not any(c.get("resolution")=="UNRESOLVED" for c in active_cohorts):
            break

    overall_buy=_cluster_conversion_points(
        [x for x in resolved_points if x.get("conversion_flow")=="BUY"],tolerance
    )
    overall_sell=_cluster_conversion_points(
        [x for x in resolved_points if x.get("conversion_flow")=="SELL"],tolerance
    )

    graph_rows=[{
        "stage":0,"stage_label":"Anchor","side":"ANCHOR","price":anchor,
        "flow":"ANCHOR","conversion_type":str(anchor_kind),"stack_count":1,
        "weighted_strength":1.0,
    }]
    for point in resolved_points:
        graph_rows.append({
            "stage":int(point.get("resolved_on_stage",point["stage"])),"stage_label":f"Stage {int(point.get('resolved_on_stage',point['stage']))}",
            "side":point.get("side"),"price":float(point["price"]),
            "flow":point.get("conversion_flow"),"conversion_type":point.get("conversion_type"),
            "stack_count":1,"weighted_strength":float(point.get("weight",1.0)),
        })

    return {
        "available":True,"anchor_price":anchor,"anchor_kind":str(anchor_kind),
        "rr_multiple":rr,"merge_tolerance":tolerance,
        "path_mode":str(path_mode or "AUTO").upper(),
        "reversal_threshold":reversal_threshold,
        "continuation_reserve_factor":continuation_reserve_factor,
        "min_reversal_cluster_share":min_reversal_cluster_share,
        "sequential_confirmation":sequential_confirmation,
        "stage_count":len(stage_summaries),"requested_stage_count":len(stages),
        "stages":stage_summaries,"cohorts":all_cohorts,
        "tp_conversion_points":all_tp_points,"stop_conversion_points":all_stop_points,
        "resolved_conversion_points":resolved_points,
        "overall_buy_clusters":overall_buy,"overall_sell_clusters":overall_sell,
        "graph_rows":graph_rows,"simulated_candles":simulated_candles,
        "compression_events":compression_events,
        "compressed_paths":bool(compression_events),"audit_truncated":audit_truncated,
        "active_cohorts_end":[{
            "stage":c.get("stage"),"side":c.get("side"),"entry":c.get("entry"),
            "stop":c.get("stop"),"target_2r":c.get("target_2r"),"weight":c.get("weight"),
            "path_id":c.get("path_id"),"entry_source":c.get("entry_source"),
        } for c in active_cohorts if c.get("resolution")=="UNRESOLVED"][:5000],
        "truncated":False,
        "external_seeds_used":[s for s in (external_seeds or [])],
        "method_note":(
            "This is a path-aware scenario model, not observed order flow. V57 checks reachable conversion clusters in path order and requires counter-flow to overcome unresolved continuation reserve before confirming a reversal. The simulated direction determines which event is hit first: "
            "DOWN resolves LONG stops and SHORT 2R TPs; UP resolves SHORT stops and LONG 2R TPs. The highest-weight reachable cluster is the "
            "stage's 'most stack' destination, and every stop/TP crossed on that path becomes a weighted conversion seed. Unresolved cohorts remain active, so their new stop or 2R level can be hit on a later stage. Counter-flow strong "
            "enough to exceed the reversal threshold flips the next path direction and creates the modeled candle wick. Large branch sets are "
            "weight-preserving compressed so stage count is not capped; compression is disclosed in the output."
        ),
    }



def analyze_volume_positioning(
    ticker: str,
    config: dict | None = None,
    current_price: float | None = None,
    gex: dict | None = None,
) -> dict:
    config = config or {}
    interval = str(config.get("volume_pressure_interval", "15m"))
    if interval not in ("5m", "15m", "30m", "60m", "1h"):
        interval = "15m"
    sessions = int(config.get("volume_pressure_lookback_sessions", 10))
    try:
        intraday, daily = _download_frames(ticker.upper().strip(), interval, sessions)
    except Exception as exc:
        return {"ticker":ticker.upper().strip(),"available":False,"reason":f"market data error: {type(exc).__name__}: {exc}"}
    cfg = dict(config); cfg["volume_pressure_interval"] = interval
    result = analyze_volume_positioning_from_frames(ticker, intraday, daily, current_price=current_price, gex=gex, config=cfg)
    if result.get("available") and cfg.get("volume_pressure_include_chart", False):
        from chart_research import serialize_bars
        result["chart_rows"] = serialize_bars(intraday, 240)
    return result
