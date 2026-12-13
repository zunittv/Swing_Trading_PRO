from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import market_data as yf

from timeframe_engine import _score_frame, _resample_4h, _mark_live_price
from trade_plan import build_daily_swing_plan

NY = ZoneInfo("America/New_York")


@dataclass
class Opportunity:
    rank: int
    ticker: str
    name: str
    price: float
    day_change_pct: float
    opportunity_score: float
    daily_score: float
    four_hour_score: float
    hourly_score: float
    rsi14: float
    adx14: float
    rvol: float
    atr_pct: float
    distance_ema20_pct: float
    breakout_distance_pct: float
    market_cap: float
    volume: float
    reason: str
    trade_plan: dict[str, Any]
    match_level: int = 0
    match_label: str = "STRICT MATCH"
    criteria_fit_pct: float = 100.0
    relaxation_note: str = ""
    entry_phase: str = "BUILDING"
    entry_timing_score: float = 0.0
    impulse_pct: float = 0.0
    pullback_from_impulse_high_pct: float = 0.0
    impulse_retracement_pct: float = 0.0
    bars_since_impulse_peak: int = 0
    early_entry_note: str = ""
    late_entry_penalty: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScanResult:
    timestamp: str
    market: str
    candidate_count: int
    analyzed_count: int
    top5: list[Opportunity]
    notes: list[str]
    diagnostics: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "market": self.market,
            "candidate_count": self.candidate_count,
            "analyzed_count": self.analyzed_count,
            "top5": [x.to_dict() for x in self.top5],
            "notes": self.notes,
            "diagnostics": self.diagnostics or {},
        }


def _num(value, default=0.0) -> float:
    try:
        if isinstance(value, dict):
            value = value.get("raw", value.get("fmt", default))
        out = float(value)
        return out if np.isfinite(out) else default
    except Exception:
        return default


def _extract_quotes(payload: Any) -> list[dict]:
    if isinstance(payload, dict):
        q = payload.get("quotes")
        if isinstance(q, list):
            return [x for x in q if isinstance(x, dict)]
        for value in payload.values():
            found = _extract_quotes(value)
            if found:
                return found
    elif isinstance(payload, list):
        for value in payload:
            found = _extract_quotes(value)
            if found:
                return found
    return []


def _quote_symbol(q: dict) -> str:
    return str(q.get("symbol") or q.get("ticker") or q.get("id") or "").upper().strip()


def _quote_meta(q: dict) -> dict:
    price = _num(q.get("regularMarketPrice", q.get("intradayprice", q.get("price"))))
    change = _num(q.get("regularMarketChangePercent", q.get("percentchange", q.get("changePercent"))))
    volume = _num(q.get("regularMarketVolume", q.get("dayvolume", q.get("volume"))))
    avg_volume = _num(q.get("averageDailyVolume3Month", q.get("avgdailyvol3m")))
    market_cap = _num(q.get("marketCap", q.get("intradaymarketcap")))
    name = str(q.get("shortName") or q.get("longName") or q.get("displayName") or _quote_symbol(q))
    return {
        "symbol": _quote_symbol(q),
        "name": name,
        "price": price,
        "change": change,
        "volume": volume,
        "avg_volume": avg_volume,
        "market_cap": market_cap,
        "quote_type": str(q.get("quoteType", q.get("typeDisp", ""))).upper(),
    }



def _market_phase() -> str:
    now = datetime.now(NY)
    if now.weekday() >= 5:
        return "CLOSED"
    minutes = now.hour * 60 + now.minute
    if 4 * 60 <= minutes < 9 * 60 + 30:
        return "PREMARKET"
    if 9 * 60 + 30 <= minutes < 16 * 60:
        return "REGULAR"
    if 16 * 60 <= minutes < 20 * 60:
        return "POSTMARKET"
    return "OVERNIGHT"


def _region_queries(config: dict) -> list[tuple[str, list[str]]]:
    market = str(config.get("scanner_market", "US")).upper()
    regions = []
    if market in ("US", "US + CANADA", "BOTH"):
        regions.append(("us", ["NMS", "NYQ", "ASE"]))
    if market in ("CANADA", "US + CANADA", "BOTH"):
        regions.append(("ca", ["TOR", "NEO", "CNQ", "VAN"]))
    return regions or [("us", ["NMS", "NYQ", "ASE"])]


def discover_candidates(config: dict) -> tuple[list[dict], list[str]]:
    """
    Progressive discovery pool.

    Instead of screening only the strict day-change / volume / market-cap floors,
    fetch one broader liquid pool and tag every symbol by how far it is from the
    user's strict discovery criteria. Strict names remain first.
    """
    min_price = float(config.get("scanner_min_price", 2.0))
    max_price = float(config.get("scanner_max_price", 500.0))
    min_volume = int(config.get("scanner_min_volume", 500_000))
    min_market_cap = float(config.get("scanner_min_market_cap", 300_000_000))
    configured_min_change = float(config.get("scanner_min_change_pct", 0.25))
    early_mode = str(config.get("scanner_momentum_timing_mode","EARLY ENTRY")).upper()=="EARLY ENTRY"
    min_change = (
        min(configured_min_change, float(config.get("scanner_early_discovery_min_change_pct",-2.0)))
        if early_mode else configured_min_change
    )
    discovery_limit = min(250, max(
        int(config.get("scanner_discovery_limit", 120)),
        int(config.get("scanner_fallback_candidate_limit", 90)),
    ))

    progressive = bool(config.get("scanner_progressive_fallback", True))
    phase = _market_phase()
    extended_session = phase != "REGULAR"
    broad_volume = min_volume * (0.35 if progressive else 1.0)
    broad_cap = min_market_cap * (0.35 if progressive else 1.0)
    broad_change = min_change - (3.0 if progressive else 0.0)

    raw_quotes: list[dict] = []
    notes: list[str] = []

    for region, exchanges in _region_queries(config):
        try:
            filters = [
                yf.EquityQuery("eq", ["region", region]),
                yf.EquityQuery("is-in", ["exchange", *exchanges]),
                yf.EquityQuery("gte", ["intradayprice", min_price]),
                yf.EquityQuery("lte", ["intradayprice", max_price]),
                yf.EquityQuery("gte", ["intradaymarketcap", max(10_000_000, broad_cap)]),
            ]
            # Before/after the regular session Yahoo's day-volume and percent-change
            # screener fields can describe the prior regular session or be incomplete.
            # Keep discovery broad; technical scoring will use pre/post bars.
            if not extended_session:
                filters.extend([
                    yf.EquityQuery("gte", ["dayvolume", int(max(10_000, broad_volume))]),
                    yf.EquityQuery("gte", ["percentchange", broad_change]),
                ])
            query = yf.EquityQuery("and", filters)
            response = yf.screen(
                query,
                size=discovery_limit,
                sortField=("percentchange" if not extended_session else "intradaymarketcap"),
                sortAsc=False,
            )
            raw_quotes.extend(_extract_quotes(response))
        except Exception as exc:
            notes.append(f"Custom {region.upper()} screen unavailable: {type(exc).__name__}")

    # One predefined pass only; all returned names are classified below.
    if str(config.get("scanner_market", "US")).upper() != "CANADA":
        for screen_name, count in (
            ("day_gainers", 80),
            ("most_actives", 80),
            ("growth_technology_stocks", 60),
            ("undervalued_growth_stocks", 50),
        ):
            try:
                raw_quotes.extend(_extract_quotes(yf.screen(screen_name, count=count)))
            except Exception as exc:
                notes.append(f"{screen_name} fallback unavailable: {type(exc).__name__}")

    def floor_ok(value: float, threshold: float, factor: float) -> bool:
        # Preserve V11 behavior when Yahoo omits a field.
        return value <= 0 or value >= threshold * factor

    dedup: dict[str, dict] = {}
    for q in raw_quotes:
        meta = _quote_meta(q)
        s = meta["symbol"]
        if not s or s.startswith("^"):
            continue
        qt = meta["quote_type"]
        if qt and "EQUITY" not in qt and "STOCK" not in qt:
            continue
        if meta["price"] and not (min_price <= meta["price"] <= max_price):
            continue

        # Broadest safety envelope. Price bounds never relax.
        if (not extended_session) and meta["volume"] and meta["volume"] < broad_volume:
            continue
        if meta["market_cap"] and meta["market_cap"] < broad_cap:
            continue
        if (not extended_session) and meta["change"] < broad_change:
            continue

        change_strict = meta["change"] >= min_change
        change_near = meta["change"] >= min_change - 0.75
        change_relaxed = meta["change"] >= min_change - 1.75
        if extended_session:
            # Do not let a stale regular-session % change eliminate a pre/post setup.
            change_strict = True
            change_near = True
            change_relaxed = True

        strict = (
            floor_ok(meta["volume"], min_volume, 1.00)
            and floor_ok(meta["market_cap"], min_market_cap, 1.00)
            and change_strict
        )
        near = (
            floor_ok(meta["volume"], min_volume, 0.75)
            and floor_ok(meta["market_cap"], min_market_cap, 0.75)
            and change_near
        )
        relaxed = (
            floor_ok(meta["volume"], min_volume, 0.50)
            and floor_ok(meta["market_cap"], min_market_cap, 0.50)
            and change_relaxed
        )

        if strict:
            level = 0
        elif near and progressive:
            level = 1
        elif relaxed and progressive:
            level = 2
        elif progressive:
            level = 3
        else:
            continue

        meta["_discovery_level"] = level
        old = dedup.get(s)
        if old is None or level < old.get("_discovery_level", 99) or (
            level == old.get("_discovery_level", 99) and meta["change"] > old["change"]
        ):
            dedup[s] = meta

    candidates = list(dedup.values())
    for m in candidates:
        vol_ratio = m["volume"] / m["avg_volume"] if m["avg_volume"] > 0 else 1.0
        if early_mode:
            # Do not make "already up the most today" the discovery priority.
            # Flat/slightly red names can be the exact pre-run dip or first pullback.
            ch=float(m["change"])
            change_component=max(0.0,6.0-abs(ch-0.5)*1.25)
            if -2.5<=ch<=3.5:
                change_component+=3.0
        else:
            change_component=min(12.0,max(0.0,m["change"]))*2.0
        m["pre_score"] = (
            change_component
            + min(3.0, max(0.0, vol_ratio)) * 5.0
            + min(6.0, max(0.0, np.log10(max(m["market_cap"], 1)) - 7.5))
        )

    candidates.sort(key=lambda x: (x.get("_discovery_level", 3), -x.get("pre_score", 0.0)))

    fallback_limit = max(
        int(config.get("scanner_candidate_limit", 35)),
        int(config.get("scanner_fallback_candidate_limit", 90)),
    )
    limit = max(10, min(120, fallback_limit))
    candidates = candidates[:limit]

    counts = {level: sum(1 for x in candidates if x.get("_discovery_level") == level) for level in range(4)}
    notes.append(
        "Momentum discovery tiers: "
        f"strict {counts[0]}, near {counts[1]}, relaxed {counts[2]}, broad fallback {counts[3]}."
    )
    if early_mode:
        notes.append(
            f"Early Entry discovery allows current-day change down to {min_change:.1f}% at the strict threshold "
            "and no longer prioritizes the biggest current gainers."
        )
    if extended_session:
        notes.append(
            f"{phase}: discovery does not require Yahoo day-volume/percent-change fields; "
            "technical scoring still uses pre/post-market hourly bars."
        )
    return candidates, notes


def _momentum_match(day, four, hour, opp_score: float, discovery_level: int, config: dict, timing: dict | None = None) -> tuple[int, float, str]:
    """
    Return the minimum relaxation level needed for this technical setup.

    In EARLY ENTRY mode, preferred timing phases can achieve strict/near status
    before the breakout is mature, while LATE / EXTENDED names are demoted.
    """
    timing=timing or {}
    early_mode=str(config.get("scanner_momentum_timing_mode","EARLY ENTRY")).upper()=="EARLY ENTRY"
    phase=str(timing.get("entry_phase","BUILDING"))
    timing_score=float(timing.get("entry_timing_score",50.0))
    preferred_phase=phase in ("PRE-RUN DIP / COIL","FIRST PULLBACK","EARLY BREAKOUT WATCH")

    strict = (
        day.score >= 5.0
        and (day.macd_hist > 0 or day.price >= day.ema20)
        and (not early_mode or (preferred_phase and timing_score>=float(config.get("scanner_early_entry_min_score",62.0))))
    )

    bullish_checks = sum([
        day.price >= day.ema20,
        day.price >= day.ema50,
        day.macd_hist > 0,
        day.plus_di > day.minus_di,
        four.score >= 5.0,
        hour.score >= 5.0,
        four.macd_hist > 0,
        hour.macd_hist > 0,
    ])

    atr = max(float(getattr(day, "atr", 0.0)), 1e-9)
    near = (
        day.score >= 4.5
        and opp_score >= 50.0
        and (
            day.price >= day.ema50
            or day.macd_hist >= -0.15 * atr
            or bullish_checks >= 4
        )
    )
    relaxed = (
        day.score >= 4.0
        and opp_score >= 44.0
        and bullish_checks >= 3
        and (day.price >= day.ema200 or four.score >= 5.0)
    )
    fallback = (
        day.score >= 3.25
        and opp_score >= float(config.get("scanner_min_fallback_opportunity_score", 38.0))
        and bullish_checks >= 2
    )

    if early_mode and phase=="LATE / EXTENDED":
        strict=False
        near=False
        # Keep late names visible only as fallback/closest references.
        relaxed=False

    if early_mode and preferred_phase and timing_score>=55:
        near = near or (day.score>=4.25 and opp_score>=45 and bullish_checks>=3)

    if strict:
        technical_level = 0
        note = f"Preferred early-entry momentum phase: {phase} ({timing_score:.0f}/100 timing)."
    elif near:
        technical_level = 1
        note = "Slightly misses the strict momentum filter but retains most bullish structure."
    elif relaxed:
        technical_level = 2
        note = "Moderately relaxed momentum match; technical confirmation is incomplete."
    elif fallback:
        technical_level = 3
        note = "Broad fallback match; some bullish ingredients are present but the strict setup is not complete."
    elif bool(config.get("scanner_progressive_fallback", True)) and opp_score >= 30.0 and bullish_checks >= 1:
        technical_level = 4
        note = "Closest available analyzed momentum candidate; use extra caution."
    else:
        return 99, 0.0, "Does not meet even the fallback momentum envelope."

    level = max(int(discovery_level), technical_level)
    labels = {
        0: "STRICT MATCH",
        1: "NEAR MATCH",
        2: "RELAXED MATCH",
        3: "FALLBACK MATCH",
        4: "CLOSEST AVAILABLE",
    }
    base_fit = {0: 100.0, 1: 87.0, 2: 73.0, 3: 58.0, 4: 45.0}.get(level, 35.0)
    # Slightly reward stronger raw opportunity scores within the same tier.
    fit = max(35.0, min(100.0, base_fit + (opp_score - 55.0) * 0.12))
    if discovery_level > technical_level:
        note += f" Discovery filters required relaxation level {discovery_level}."
    return level, round(fit, 1), f"{labels.get(level, 'FALLBACK')} — {note}"

def _batch_slice(df: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        level0 = set(map(str, out.columns.get_level_values(0)))
        level1 = set(map(str, out.columns.get_level_values(1))) if out.columns.nlevels > 1 else set()
        try:
            if symbol in level0:
                out = out[symbol]
            elif symbol in level1:
                out = out.xs(symbol, axis=1, level=1, drop_level=True)
            else:
                return pd.DataFrame()
        except Exception:
            return pd.DataFrame()
    out.columns = [str(c).title() for c in out.columns]
    needed = {"Open", "High", "Low", "Close", "Volume"}
    if not needed.issubset(set(out.columns)):
        return pd.DataFrame()
    return out[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])



def _intraday_window() -> tuple[datetime, datetime]:
    """
    Keep the requested intraday range safely inside Yahoo's documented
    last-60-days window. End is 'now'; start is 58 days earlier to leave
    timezone/boundary margin.
    """
    end = datetime.now(NY)
    start = end - timedelta(days=58)
    return start, end


def _download_hourly_batch(symbols: list[str]) -> tuple[pd.DataFrame, str, list[str]]:
    """Robust 1H batch fetch with only documented period/date forms."""
    errors: list[str] = []
    start, end = _intraday_window()

    try:
        df = yf.download(
            symbols,
            start=start,
            end=end,
            interval="1h",
            auto_adjust=True,
            progress=False,
            threads=True,
            prepost=True,
            group_by="ticker",
        )
        if df is not None and not df.empty:
            return df, "58d start/end", errors
        errors.append("58d start/end batch returned empty")
    except Exception as exc:
        errors.append(f"58d start/end batch: {type(exc).__name__}: {exc}")

    # 1mo is an explicitly documented valid yfinance period and still provides
    # enough 1H bars for the current scanner minimum.
    try:
        df = yf.download(
            symbols,
            period="1mo",
            interval="1h",
            auto_adjust=True,
            progress=False,
            threads=True,
            prepost=True,
            group_by="ticker",
        )
        if df is not None and not df.empty:
            return df, "1mo batch fallback", errors
        errors.append("1mo batch fallback returned empty")
    except Exception as exc:
        errors.append(f"1mo batch fallback: {type(exc).__name__}: {exc}")

    return pd.DataFrame(), "failed", errors


def _download_single_hourly(symbol: str) -> tuple[pd.DataFrame, str]:
    """
    Repair a missing ticker from a partial multi-ticker batch.
    Try Ticker.history(start/end), then documented period='1mo'.
    """
    start, end = _intraday_window()
    try:
        df = yf.Ticker(symbol).history(
            start=start,
            end=end,
            interval="1h",
            auto_adjust=True,
            prepost=True,
        )
        if df is not None and not df.empty:
            return _batch_slice(df, symbol), "single 58d start/end"
    except Exception:
        pass

    try:
        df = yf.Ticker(symbol).history(
            period="1mo",
            interval="1h",
            auto_adjust=True,
            prepost=True,
        )
        if df is not None and not df.empty:
            return _batch_slice(df, symbol), "single 1mo fallback"
    except Exception:
        pass

    return pd.DataFrame(), "single fetch failed"



def _rsi14_series(close: pd.Series) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    avg_loss = loss.ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return (100.0 - 100.0 / (1.0 + rs)).fillna(50.0)


def _early_momentum_timing(
    hourly_frame: pd.DataFrame,
    day,
    four,
    hour,
    config: dict,
) -> dict[str, Any]:
    """
    Classify where the ticker sits in the *timing* of a momentum swing.

    Priority setups:
      PRE-RUN DIP / COIL
      FIRST PULLBACK

    Late/extended momentum is explicitly penalized so a technically strong name
    does not rank at the top merely because the run already happened.
    """
    out = {
        "entry_phase": "BUILDING",
        "entry_timing_score": 50.0,
        "impulse_pct": 0.0,
        "pullback_from_impulse_high_pct": 0.0,
        "impulse_retracement_pct": 0.0,
        "bars_since_impulse_peak": 0,
        "early_entry_note": "Momentum structure is building but has not reached a preferred early-entry state.",
        "late_entry_penalty": 0.0,
    }
    if hourly_frame is None or len(hourly_frame) < 35:
        return out

    x=hourly_frame[["Open","High","Low","Close","Volume"]].dropna(subset=["Open","High","Low","Close"]).copy()
    if len(x)<35:
        return out

    close=x["Close"].astype(float)
    high=x["High"].astype(float)
    low=x["Low"].astype(float)
    vol=pd.to_numeric(x["Volume"],errors="coerce").fillna(0.0)

    current=float(close.iloc[-1])
    ema9=float(close.ewm(span=9,adjust=False).mean().iloc[-1])
    ema20=float(close.ewm(span=20,adjust=False).mean().iloc[-1])
    atr_series=(pd.concat([
        high-low,
        (high-close.shift()).abs(),
        (low-close.shift()).abs(),
    ],axis=1).max(axis=1).rolling(14).mean())
    atr=float(atr_series.iloc[-1]) if np.isfinite(atr_series.iloc[-1]) else max(current*0.01,1e-6)

    macd=close.ewm(span=12,adjust=False).mean()-close.ewm(span=26,adjust=False).mean()
    signal=macd.ewm(span=9,adjust=False).mean()
    hist=macd-signal
    rsi=float(_rsi14_series(close).iloc[-1])
    hist_now=float(hist.iloc[-1])
    hist_prev=float(hist.iloc[-2])
    hist_rising=hist_now>hist_prev

    # Find a recent impulse peak and the swing low immediately preceding it.
    lookback=min(20,len(x))
    begin=len(x)-lookback
    peak_search_start=max(begin,len(x)-10)
    peak_rel=int(np.argmax(high.iloc[peak_search_start:].to_numpy()))
    peak_idx=peak_search_start+peak_rel
    peak=float(high.iloc[peak_idx])
    pre_start=max(begin,peak_idx-9)
    impulse_low=float(low.iloc[pre_start:peak_idx+1].min())
    impulse_range=max(0.0,peak-impulse_low)
    impulse_pct=(impulse_range/impulse_low*100.0) if impulse_low>0 else 0.0
    bars_since_peak=max(0,len(x)-1-peak_idx)
    pullback_from_peak=max(0.0,(peak-current)/peak*100.0) if peak>0 else 0.0
    retrace_pct=(max(0.0,peak-current)/impulse_range*100.0) if impulse_range>0 else 0.0

    ema20_distance=(current/ema20-1.0)*100.0 if ema20>0 else 99.0
    prior_high=float(high.iloc[-13:-1].max()) if len(x)>=13 else float(high.iloc[:-1].max())
    below_prior_high=max(0.0,(prior_high/current-1.0)*100.0) if current>0 else 99.0

    recent_ranges=(high-low)
    compression=1.0
    if len(recent_ranges)>=14:
        base=float(recent_ranges.iloc[-14:-4].mean())
        recent=float(recent_ranges.iloc[-4:].mean())
        if base>0:
            compression=recent/base

    recent_vol=float(vol.iloc[-3:].mean()) if len(vol)>=3 else 0.0
    base_vol=float(vol.iloc[-13:-3].mean()) if len(vol)>=13 else 0.0
    volume_cooling=(base_vol>0 and recent_vol<=base_vol*0.90)

    higher_trend=(
        float(getattr(day,"score",0))>=5.0
        and float(getattr(four,"score",0))>=5.0
        and float(getattr(day,"price",current))>=float(getattr(day,"ema50",0))
    )
    trend_quality=0.0
    trend_quality += 12 if float(getattr(day,"score",0))>=6.0 else 7 if float(getattr(day,"score",0))>=5.0 else 0
    trend_quality += 10 if float(getattr(four,"score",0))>=6.0 else 5 if float(getattr(four,"score",0))>=5.0 else 0
    trend_quality += 5 if float(getattr(day,"plus_di",0))>float(getattr(day,"minus_di",0)) else 0

    min_impulse=float(config.get("scanner_first_pullback_min_impulse_pct",3.0))
    max_peak_pullback=float(config.get("scanner_first_pullback_max_from_peak_pct",6.0))
    min_retrace=float(config.get("scanner_first_pullback_min_retrace_pct",12.0))
    max_retrace=float(config.get("scanner_first_pullback_max_retrace_pct",58.0))
    max_pre_ema=float(config.get("scanner_pre_run_max_distance_ema20_pct",3.5))

    first_pullback=(
        higher_trend
        and impulse_pct>=min_impulse
        and bars_since_peak<=4
        and 0.35<=pullback_from_peak<=max_peak_pullback
        and min_retrace<=retrace_pct<=max_retrace
        and current>=ema20*0.985
        and 38<=rsi<=75
    )

    # Pre-run dip/coil: higher trend intact but hourly momentum has reset instead
    # of already being extended. A rising near-zero histogram earns extra credit.
    hist_near_zero=abs(hist_now)<=max(atr*0.30,1e-9)
    pre_run=(
        higher_trend
        and -1.75<=ema20_distance<=max_pre_ema
        and 40<=rsi<=63
        and below_prior_high<=7.0
        and (hist_rising or hist_near_zero)
        and not (impulse_pct>=min_impulse and pullback_from_peak<0.35 and bars_since_peak<=2)
    )

    late_ema=float(config.get("scanner_late_extension_ema20_pct",7.0))
    late_rsi=float(config.get("scanner_late_rsi14",72.0))
    broke_prior_high=(current>prior_high and prior_high>0)
    breakout_extension=((current/prior_high)-1.0)*100.0 if broke_prior_high else 0.0
    active_first_retrace=(
        impulse_pct>=min_impulse
        and pullback_from_peak>=0.35
        and min_retrace<=retrace_pct<=max_retrace
        and bars_since_peak<=4
    )
    late=(
        ema20_distance>=late_ema
        or breakout_extension>=3.0
        or (rsi>=late_rsi and not active_first_retrace)
        or (
            impulse_pct>=min_impulse
            and pullback_from_peak<0.35
            and bars_since_peak<=2
            and ema20_distance>=4.0
        )
    )

    score=trend_quality
    phase="BUILDING"
    note="Trend is constructive, but wait for a cleaner hourly reset or first pullback."
    penalty=0.0

    if first_pullback:
        phase="FIRST PULLBACK"
        score+=48
        if 20<=retrace_pct<=45:
            score+=10
        if hist_now>0 or hist_rising:
            score+=5
        if current>=ema9:
            score+=3
        if volume_cooling:
            score+=3
        note=(
            f"Fresh {impulse_pct:.1f}% hourly impulse; first pullback is {pullback_from_peak:.1f}% off the peak "
            f"({retrace_pct:.0f}% retracement). Higher-timeframe trend remains intact."
        )
    elif pre_run:
        phase="PRE-RUN DIP / COIL"
        score+=45
        if hist_rising:
            score+=8
        if compression<=0.85:
            score+=5
        if volume_cooling:
            score+=4
        if -0.5<=ema20_distance<=2.0:
            score+=5
        note=(
            f"Hourly momentum has reset near EMA20 ({ema20_distance:+.1f}%) while the Daily/4H trend remains constructive. "
            f"Price is {below_prior_high:.1f}% below the recent hourly high; watch for the next expansion."
        )
    elif below_prior_high<=2.5 and higher_trend and ema20_distance<4.5 and rsi<68:
        phase="EARLY BREAKOUT WATCH"
        score+=34
        if hist_rising:
            score+=6
        note=(
            f"Only {below_prior_high:.1f}% below the recent hourly high with trend intact and no major extension yet. "
            "Prefer a small dip/retest rather than chasing the break."
        )
    else:
        score+=18 if higher_trend else 6

    if late and not first_pullback:
        phase="LATE / EXTENDED" if phase=="BUILDING" or phase=="EARLY BREAKOUT WATCH" else phase
        penalty=18.0
        if ema20_distance>=12 or rsi>=78:
            penalty=28.0
        score-=penalty
        if phase=="LATE / EXTENDED":
            note=(
                f"Momentum is already extended ({ema20_distance:+.1f}% vs hourly EMA20, RSI {rsi:.0f}); "
                "wait for a pullback instead of chasing."
            )

    out.update({
        "entry_phase":phase,
        "entry_timing_score":round(max(0.0,min(100.0,score)),1),
        "impulse_pct":round(impulse_pct,2),
        "pullback_from_impulse_high_pct":round(pullback_from_peak,2),
        "impulse_retracement_pct":round(retrace_pct,1),
        "bars_since_impulse_peak":int(bars_since_peak),
        "early_entry_note":note,
        "late_entry_penalty":round(penalty,1),
    })
    return out


def _opportunity_score(day, four, hour, timing: dict | None = None, config: dict | None = None) -> tuple[float, float, list[str]]:
    config=config or {}
    timing=timing or {}
    early_mode=str(config.get("scanner_momentum_timing_mode","EARLY ENTRY")).upper()=="EARLY ENTRY"

    score = (day.score / 12.0) * 36.0 + (four.score / 12.0) * 23.0 + (hour.score / 12.0) * 13.0
    reasons: list[str] = []

    # Trend/momentum are confirmation. In early-entry mode they no longer
    # dominate the score after a stock is already stretched.
    momentum_bonus = 0.0
    if 45 <= day.rsi14 <= 68:
        momentum_bonus += 2.0
        reasons.append(f"daily RSI {day.rsi14:.0f} constructive")
    if day.macd_hist > 0:
        momentum_bonus += 2.0
        reasons.append("daily MACD histogram positive")
    if day.plus_di > day.minus_di:
        momentum_bonus += 1.0
    score += momentum_bonus

    # Volume matters, but huge post-run volume is not automatically an entry.
    vol_bonus = min(4.0, max(0.0, day.completed_bar_rvol / 2.0 * 4.0))
    score += vol_bonus
    if day.completed_bar_rvol >= 1.2:
        reasons.append(f"RVOL {day.completed_bar_rvol:.1f}x")

    # Early mode prefers *approaching* resistance or retesting it, not being
    # several percent through the breakout already.
    if day.price >= day.resistance20:
        breakout_distance = 0.0
        breakout_bonus = 1.0 if early_mode else 5.0
        reasons.append("at/above 20-day breakout level")
    else:
        breakout_distance = ((day.resistance20 / day.price) - 1.0) * 100 if day.price else 99.0
        if breakout_distance <= 2.0:
            breakout_bonus = 5.0 if early_mode else 4.0
            reasons.append(f"{breakout_distance:.1f}% below 20-day resistance")
        elif breakout_distance <= 5.0:
            breakout_bonus = 3.0 if early_mode else 2.0
        else:
            breakout_bonus = 0.0
    score += breakout_bonus

    if day.price > day.ema20 > day.ema50:
        score += 3.0
        reasons.append("price > EMA20 > EMA50")
    if four.score >= 6.0 and hour.score >= 5.0:
        score += 2.0
        reasons.append("1h + 4h trend supports setup")

    timing_score=float(timing.get("entry_timing_score",50.0))
    phase=str(timing.get("entry_phase","BUILDING"))
    if early_mode:
        # Roughly ±12 points from timing plus explicit preferred-phase boost.
        score += (timing_score-50.0)*0.24
        if phase=="PRE-RUN DIP / COIL":
            score += 8.0
        elif phase=="FIRST PULLBACK":
            score += 9.0
        elif phase=="EARLY BREAKOUT WATCH":
            score += 3.0
        elif phase=="LATE / EXTENDED":
            score -= 12.0
        reasons.insert(0,f"{phase} · timing {timing_score:.0f}/100")
    else:
        score += (timing_score-50.0)*0.08

    # Stronger late-entry penalties than V28.
    if day.price_vs_ema20_pct > 15:
        score -= 12.0
        reasons.append("late-entry penalty: >15% above daily EMA20")
    elif day.price_vs_ema20_pct > 9:
        score -= 7.0
        reasons.append("late-entry penalty: >9% above daily EMA20")
    if day.rsi14 > 78:
        score -= 8.0
        reasons.append("daily RSI very overbought")
    elif day.rsi14 > 72:
        score -= 4.0

    late_pen=float(timing.get("late_entry_penalty",0.0))
    if early_mode and late_pen>0:
        # The timing helper already lowers its own timing score; this smaller
        # second penalty ensures late names do not outrank true dips.
        score-=min(8.0,late_pen*0.30)

    return round(max(0.0, min(100.0, score)), 1), round(breakout_distance, 2), reasons


def scan_market(config: dict) -> ScanResult:
    candidates, notes = discover_candidates(config)
    symbols = [x["symbol"] for x in candidates]
    meta = {x["symbol"]: x for x in candidates}

    if not symbols:
        return ScanResult(
            timestamp=datetime.now(NY).isoformat(timespec="seconds"),
            market=str(config.get("scanner_market", "US")),
            candidate_count=0,
            analyzed_count=0,
            top5=[],
            notes=notes + ["No candidates returned even after progressive discovery widening."],
            diagnostics={
                "market_phase": _market_phase(),
                "discovered": 0,
                "daily_valid": 0,
                "hourly_valid": 0,
                "four_hour_valid": 0,
                "score_success": 0,
                "qualified_after_fallback": 0,
                "hourly_period": "58d start/end → 1mo fallback",
            },
        )

    try:
        daily_batch = yf.download(
            symbols,
            period="1y",
            interval="1d",
            auto_adjust=True,
            progress=False,
            threads=True,
            group_by="ticker",
        )
    except Exception as exc:
        daily_batch = pd.DataFrame()
        notes.append(f"Daily batch download failed: {type(exc).__name__}")

    hourly_batch, hourly_source, hourly_errors = _download_hourly_batch(symbols)
    for err in hourly_errors:
        notes.append(f"Hourly data attempt: {err}")

    opportunities: list[Opportunity] = []
    quote_ts = datetime.now(NY).isoformat(timespec="seconds")
    technically_analyzed = 0
    diag = {
        "market_phase": _market_phase(),
        "discovered": len(candidates),
        "daily_batch_empty": bool(daily_batch is None or daily_batch.empty),
        "hourly_batch_empty": bool(hourly_batch is None or hourly_batch.empty),
        "daily_valid": 0,
        "hourly_valid": 0,
        "four_hour_valid": 0,
        "score_success": 0,
        "qualified_after_fallback": 0,
        "hourly_period": "58d start/end → 1mo fallback",
        "hourly_source": hourly_source,
        "single_hourly_repairs": 0,
        "single_hourly_failures": 0,
        "one_hour_bar_counts": [],
        "four_hour_bar_counts": [],
        "four_hour_score_failures": 0,
        "score_errors": [],
    }

    for symbol in symbols:
        d = _batch_slice(daily_batch, symbol)
        h = _batch_slice(hourly_batch, symbol)

        if len(h) < 80:
            repaired_h, repair_source = _download_single_hourly(symbol)
            if len(repaired_h) >= 80:
                h = repaired_h
                diag["single_hourly_repairs"] += 1
            else:
                diag["single_hourly_failures"] += 1

        diag["one_hour_bar_counts"].append(int(len(h)))
        if len(d) >= 80:
            diag["daily_valid"] += 1
        if len(h) >= 80:
            diag["hourly_valid"] += 1
        if len(d) < 80 or len(h) < 80:
            continue

        m = meta[symbol]
        live_price = m.get("price") or float(d["Close"].iloc[-1])

        try:
            d_mark, _ = _mark_live_price(d, live_price, quote_ts, "1D")
            h_mark, _ = _mark_live_price(h, live_price, quote_ts, "1h")
            four_df = _resample_4h(h)
            diag["four_hour_bar_counts"].append(int(len(four_df)))
            if len(four_df) < 35:
                continue
            diag["four_hour_valid"] += 1
            four_mark, _ = _mark_live_price(four_df, live_price, quote_ts, "4h")

            day = _score_frame(d_mark, "1D", "Market scanner")
            hour = _score_frame(h_mark, "1h", "Market scanner")
            four = _score_frame(four_mark, "4h", "Market scanner")
        except Exception as exc:
            diag["four_hour_score_failures"] += 1
            if len(diag["score_errors"]) < 5:
                diag["score_errors"].append(f"{symbol}: {type(exc).__name__}: {exc}")
            continue

        technically_analyzed += 1
        diag["score_success"] += 1
        timing = _early_momentum_timing(h_mark, day, four, hour, config)
        opp_score, breakout_distance, reasons = _opportunity_score(day, four, hour, timing, config)
        level, fit, relaxation_note = _momentum_match(
            day, four, hour, opp_score, int(m.get("_discovery_level", 0)), config, timing
        )
        if level >= 99:
            continue
        diag["qualified_after_fallback"] += 1

        if not reasons:
            reasons = ["multi-timeframe technical score improving"]
        timing_note=str(timing.get("early_entry_note","")).strip()
        if timing_note:
            reasons.insert(0,timing_note)
        if level > 0:
            reasons.insert(0, relaxation_note)

        setup_type = (
            "momentum_early"
            if str(config.get("scanner_momentum_timing_mode","EARLY ENTRY")).upper()=="EARLY ENTRY"
            else "momentum"
        )
        trade_plan = build_daily_swing_plan(day, four, setup_type).to_dict()
        labels = {
            0: "STRICT MATCH",
            1: "NEAR MATCH",
            2: "RELAXED MATCH",
            3: "FALLBACK MATCH",
            4: "CLOSEST AVAILABLE",
        }

        opportunities.append(Opportunity(
            rank=0,
            ticker=symbol,
            name=m.get("name", symbol),
            price=round(float(live_price), 4),
            day_change_pct=round(float(m.get("change", 0.0)), 2),
            opportunity_score=opp_score,
            daily_score=day.score,
            four_hour_score=four.score,
            hourly_score=hour.score,
            rsi14=day.rsi14,
            adx14=day.adx14,
            rvol=day.completed_bar_rvol,
            atr_pct=day.atr_pct,
            distance_ema20_pct=day.price_vs_ema20_pct,
            breakout_distance_pct=breakout_distance,
            market_cap=float(m.get("market_cap", 0.0)),
            volume=float(m.get("volume", 0.0)),
            reason=" · ".join(reasons[:5]),
            trade_plan=trade_plan,
            match_level=level,
            match_label=labels[level],
            criteria_fit_pct=fit,
            relaxation_note=relaxation_note,
            entry_phase=str(timing.get("entry_phase","BUILDING")),
            entry_timing_score=float(timing.get("entry_timing_score",0)),
            impulse_pct=float(timing.get("impulse_pct",0)),
            pullback_from_impulse_high_pct=float(timing.get("pullback_from_impulse_high_pct",0)),
            impulse_retracement_pct=float(timing.get("impulse_retracement_pct",0)),
            bars_since_impulse_peak=int(timing.get("bars_since_impulse_peak",0)),
            early_entry_note=str(timing.get("early_entry_note","")),
            late_entry_penalty=float(timing.get("late_entry_penalty",0)),
        ))

    # Strict matches always outrank fallback matches. Within each tier, use the
    # original opportunity score.
    timing_priority = {
        "PRE-RUN DIP / COIL": 0,
        "FIRST PULLBACK": 0,
        "EARLY BREAKOUT WATCH": 1,
        "BUILDING": 2,
        "LATE / EXTENDED": 4,
    }
    opportunities.sort(
        key=lambda x: (
            x.match_level,
            timing_priority.get(x.entry_phase, 3),
            -x.entry_timing_score,
            -x.opportunity_score,
        )
    )

    target = max(1, min(5, int(config.get("scanner_target_count", 5))))
    top = opportunities[:target]
    for i, x in enumerate(top, start=1):
        x.rank = i

    if top:
        highest_level = max(x.match_level for x in top)
        level_names = {
            0: "strict",
            1: "near-match",
            2: "relaxed",
            3: "fallback",
            4: "closest-available",
        }
        notes.append(
            f"Momentum Top {len(top)} filled through {level_names.get(highest_level, 'fallback')} tier. "
            "Strict matches remain ranked ahead of relaxed matches."
        )
    if len(top) < target:
        notes.append(
            f"Only {len(top)} technically analyzable momentum names were available after all fallback tiers; "
            f"target was {target}."
        )

    if diag["one_hour_bar_counts"]:
        vals = diag["one_hour_bar_counts"]
        diag["one_hour_bars_min"] = int(min(vals))
        diag["one_hour_bars_max"] = int(max(vals))
        diag["one_hour_bars_median"] = float(np.median(vals))
    if diag["four_hour_bar_counts"]:
        vals = diag["four_hour_bar_counts"]
        diag["four_hour_bars_min"] = int(min(vals))
        diag["four_hour_bars_max"] = int(max(vals))
        diag["four_hour_bars_median"] = float(np.median(vals))

    if diag["hourly_batch_empty"]:
        notes.append(f"DIAGNOSTIC: Yahoo hourly batch failed after explicit 58-day start/end and 1mo fallback. Source={hourly_source}.")
    elif diag["hourly_valid"] == 0 and len(candidates):
        notes.append(f"DIAGNOSTIC: Candidates were discovered, but none had >=80 usable 1-hour bars even after per-ticker repair. Repairs={diag['single_hourly_repairs']}, failures={diag['single_hourly_failures']}.")
    elif diag["four_hour_valid"] == 0 and diag["hourly_valid"] > 0:
        notes.append("DIAGNOSTIC: 1-hour data loaded, but no candidate produced enough 4-hour bars.")
    elif diag["qualified_after_fallback"] == 0 and diag["score_success"] > 0:
        notes.append("DIAGNOSTIC: Chart data is valid; no candidate passed even the broad technical fallback.")

    return ScanResult(
        timestamp=datetime.now(NY).isoformat(timespec="seconds"),
        market=str(config.get("scanner_market", "US")),
        candidate_count=len(candidates),
        analyzed_count=technically_analyzed,
        top5=top,
        notes=notes,
        diagnostics=diag,
    )

