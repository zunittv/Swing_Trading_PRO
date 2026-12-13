from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import market_data as yf

from scanner_engine import (
    _batch_slice, _extract_quotes, _num, _quote_meta, _region_queries, _market_phase,
    _download_hourly_batch, _download_single_hourly
)
from timeframe_engine import _mark_live_price, _resample_4h, _score_frame
from trade_plan import build_daily_swing_plan

NY = ZoneInfo("America/New_York")


@dataclass
class PullbackOpportunity:
    rank: int
    ticker: str
    name: str
    price: float
    pullback_score: float
    recent_high: float
    pullback_from_recent_high_pct: float
    high_52w: float
    pullback_from_52w_high_pct: float
    prior_uptrend_pct: float
    daily_macd: float
    daily_macd_hist: float
    daily_macd_turn_score: float
    four_hour_macd: float
    four_hour_macd_hist: float
    four_hour_macd_turn_score: float
    revenue_growth_forward_pct: float
    earnings_growth_forward_pct: float
    long_term_growth_pct: float
    analyst_target_upside_pct: float
    growth_score: float
    daily_score: float
    four_hour_score: float
    rsi14: float
    adx14: float
    market_cap: float
    reason: str
    trade_plan: dict[str, Any]
    match_level: int = 0
    match_label: str = "STRICT MATCH"
    criteria_fit_pct: float = 100.0
    relaxation_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PullbackScanResult:
    timestamp: str
    market: str
    candidate_count: int
    technically_qualified_count: int
    fundamentally_analyzed_count: int
    top5: list[PullbackOpportunity]
    notes: list[str]
    diagnostics: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "market": self.market,
            "candidate_count": self.candidate_count,
            "technically_qualified_count": self.technically_qualified_count,
            "fundamentally_analyzed_count": self.fundamentally_analyzed_count,
            "top5": [x.to_dict() for x in self.top5],
            "notes": self.notes,
            "diagnostics": self.diagnostics or {},
        }


def discover_pullback_candidates(config: dict) -> tuple[list[dict], list[str]]:
    """
    Find liquid pullback candidates once using a broad safety envelope, then
    tag each symbol by how much discovery relaxation was required.
    """
    min_price = float(config.get("scanner_min_price", 2.0))
    max_price = float(config.get("scanner_max_price", 500.0))
    min_volume = int(config.get("scanner_min_volume", 500_000))
    min_market_cap = float(config.get("scanner_min_market_cap", 300_000_000))
    min_day_change = float(config.get("pullback_scan_min_day_change_pct", -12.0))
    max_day_change = float(config.get("pullback_scan_max_day_change_pct", 4.0))
    discovery_limit = min(250, max(
        int(config.get("pullback_discovery_limit", 160)),
        int(config.get("pullback_fallback_candidate_limit", 90)),
    ))
    progressive = bool(config.get("pullback_progressive_fallback", True))
    phase = _market_phase()
    extended_session = phase != "REGULAR"

    broad_min_change = min_day_change - (8.0 if progressive else 0.0)
    broad_max_change = max_day_change + (5.0 if progressive else 0.0)
    broad_volume = min_volume * (0.35 if progressive else 1.0)
    broad_cap = min_market_cap * (0.35 if progressive else 1.0)

    raw_quotes: list[dict] = []
    notes: list[str] = []

    for region, exchanges in _region_queries(config):
        filters = [
            yf.EquityQuery("eq", ["region", region]),
            yf.EquityQuery("is-in", ["exchange", *exchanges]),
            yf.EquityQuery("gte", ["intradayprice", min_price]),
            yf.EquityQuery("lte", ["intradayprice", max_price]),
            yf.EquityQuery("gte", ["intradaymarketcap", max(10_000_000, broad_cap)]),
        ]
        if not extended_session:
            filters.extend([
                yf.EquityQuery("gte", ["dayvolume", int(max(10_000, broad_volume))]),
                yf.EquityQuery("gte", ["percentchange", broad_min_change]),
                yf.EquityQuery("lte", ["percentchange", broad_max_change]),
            ])
        sort_fields = ("dayvolume", "intradaymarketcap") if not extended_session else ("intradaymarketcap",)
        for sort_field in sort_fields:
            try:
                response = yf.screen(
                    yf.EquityQuery("and", filters),
                    size=discovery_limit,
                    sortField=sort_field,
                    sortAsc=False,
                )
                raw_quotes.extend(_extract_quotes(response))
            except Exception as exc:
                notes.append(f"Pullback {region.upper()} {sort_field} screen unavailable: {type(exc).__name__}")

    if str(config.get("scanner_market", "US")).upper() != "CANADA":
        for screen_name, count in (
            ("growth_technology_stocks", 90),
            ("undervalued_growth_stocks", 90),
            ("most_actives", 80),
            ("day_losers", 60),
        ):
            try:
                raw_quotes.extend(_extract_quotes(yf.screen(screen_name, count=count)))
            except Exception as exc:
                notes.append(f"{screen_name} growth pool unavailable: {type(exc).__name__}")

    def floor_ok(value: float, threshold: float, factor: float) -> bool:
        return value <= 0 or value >= threshold * factor

    dedup: dict[str, dict] = {}
    for q in raw_quotes:
        meta = _quote_meta(q)
        symbol = meta["symbol"]
        if not symbol or symbol.startswith("^"):
            continue
        qt = meta["quote_type"]
        if qt and "EQUITY" not in qt and "STOCK" not in qt:
            continue
        if meta["price"] and not (min_price <= meta["price"] <= max_price):
            continue
        if (not extended_session) and meta["volume"] and meta["volume"] < broad_volume:
            continue
        if meta["market_cap"] and meta["market_cap"] < broad_cap:
            continue
        if (not extended_session) and (meta["change"] < broad_min_change or meta["change"] > broad_max_change):
            continue

        day_move_strict = min_day_change <= meta["change"] <= max_day_change
        day_move_near = (min_day_change - 2.0) <= meta["change"] <= (max_day_change + 1.5)
        day_move_relaxed = (min_day_change - 5.0) <= meta["change"] <= (max_day_change + 3.0)
        if extended_session:
            day_move_strict = True
            day_move_near = True
            day_move_relaxed = True

        strict = (
            floor_ok(meta["volume"], min_volume, 1.0)
            and floor_ok(meta["market_cap"], min_market_cap, 1.0)
            and day_move_strict
        )
        near = (
            floor_ok(meta["volume"], min_volume, 0.75)
            and floor_ok(meta["market_cap"], min_market_cap, 0.75)
            and day_move_near
        )
        relaxed = (
            floor_ok(meta["volume"], min_volume, 0.50)
            and floor_ok(meta["market_cap"], min_market_cap, 0.50)
            and day_move_relaxed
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
        old = dedup.get(symbol)
        if old is None or level < old.get("_discovery_level", 99) or (
            level == old.get("_discovery_level", 99) and meta["volume"] > old["volume"]
        ):
            dedup[symbol] = meta

    candidates = list(dedup.values())
    for item in candidates:
        vol_ratio = item["volume"] / item["avg_volume"] if item["avg_volume"] > 0 else 1.0
        item["pullback_pre_score"] = (
            min(3.0, max(0.0, vol_ratio)) * 4.0
            + min(8.0, max(0.0, np.log10(max(item["market_cap"], 1)) - 7.0))
            - max(0.0, item["change"] - 2.0)
        )

    candidates.sort(key=lambda x: (x.get("_discovery_level", 3), -x.get("pullback_pre_score", 0.0)))
    limit = max(
        int(config.get("pullback_candidate_limit", 55)),
        int(config.get("pullback_fallback_candidate_limit", 90)),
    )
    candidates = candidates[:max(15, min(120, limit))]

    counts = {level: sum(1 for x in candidates if x.get("_discovery_level") == level) for level in range(4)}
    notes.append(
        "Growth-pullback discovery tiers: "
        f"strict {counts[0]}, near {counts[1]}, relaxed {counts[2]}, broad fallback {counts[3]}."
    )
    if extended_session:
        notes.append(
            f"{phase}: growth discovery does not require Yahoo day-volume/percent-change fields; "
            "the 1H/4H technical analysis still includes extended-hours bars."
        )
    return candidates, notes

def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev = df["Close"].shift(1)
    tr = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - prev).abs(),
            (df["Low"] - prev).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False, min_periods=period).mean().bfill()


def _macd_turn_metrics(df: pd.DataFrame) -> dict:
    """Reward MACD that is below zero and materially turning upward."""
    x = df.dropna(subset=["High", "Low", "Close"]).copy()
    close = x["Close"].astype(float)
    if len(close) < 40:
        return {"macd": 0.0, "hist": 0.0, "turn_score": 0.0, "upswing": False, "depth": 0.0}

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    signal = macd.ewm(span=9, adjust=False).mean()
    hist = macd - signal

    atr_now = max(1e-9, float(_atr(x).iloc[-1]))
    macd_now = float(macd.iloc[-1])
    hist_now = float(hist.iloc[-1])
    depth = macd_now / atr_now

    hist_diff = hist.diff().tail(4).dropna()
    macd_diff = macd.diff().tail(4).dropna()
    hist_up = int((hist_diff > 0).sum())
    macd_up = int((macd_diff > 0).sum())
    hist_3 = float(hist.iloc[-1] - hist.iloc[-4])
    macd_3 = float(macd.iloc[-1] - macd.iloc[-4])

    score = 0.0
    if macd_now < 0:
        score += 2.0
        if depth <= -0.35:
            score += 2.0
        elif depth <= -0.18:
            score += 1.0
    if hist_now < 0:
        score += 1.0
    if hist_up >= 3:
        score += 3.0
    elif hist_up >= 2:
        score += 2.0
    if macd_up >= 3:
        score += 2.0
    elif macd_up >= 2:
        score += 1.0
    if hist_3 > 0 and macd_3 > 0:
        score += 1.0

    return {
        "macd": macd_now,
        "hist": hist_now,
        "turn_score": min(10.0, score),
        "upswing": macd_now < 0 and hist_up >= 2 and macd_up >= 2,
        "depth": depth,
    }


def _technical_metrics(daily: pd.DataFrame, four_hour: pd.DataFrame, live_price: float) -> dict:
    d = daily.dropna(subset=["High", "Low", "Close"]).copy()
    f = four_hour.dropna(subset=["High", "Low", "Close"]).copy()
    if len(d) < 220 or len(f) < 35:
        return {}

    close = d["Close"].astype(float)
    high60 = float(d["High"].tail(60).max())
    high52 = float(d["High"].tail(252).max())
    pull60 = max(0.0, (high60 - live_price) / high60 * 100.0) if high60 else 0.0
    pull52 = max(0.0, (high52 - live_price) / high52 * 100.0) if high52 else 0.0

    prior_end = float(close.iloc[-6])
    prior_start = float(close.iloc[-31])
    prior_uptrend = (prior_end / prior_start - 1.0) * 100.0 if prior_start else 0.0

    ema50 = close.ewm(span=50, adjust=False).mean()
    ema200 = close.ewm(span=200, adjust=False).mean()
    daily_macd = _macd_turn_metrics(d)
    four_macd = _macd_turn_metrics(f)

    structure = 0.0
    if 5.0 <= pull60 <= 20.0:
        structure += 10.0
    elif 3.0 <= pull60 <= 25.0:
        structure += 7.0
    elif 2.0 <= pull60 <= 30.0:
        structure += 3.0

    if 5.0 <= pull52 <= 30.0:
        structure += 4.0
    if prior_uptrend >= 15.0:
        structure += 6.0
    elif prior_uptrend >= 8.0:
        structure += 4.0
    elif prior_uptrend >= 4.0:
        structure += 2.0

    if float(ema50.iloc[-1]) > float(ema200.iloc[-1]):
        structure += 5.0
    elif live_price > float(ema200.iloc[-1]):
        structure += 3.0

    if live_price <= high60 and live_price >= float(ema50.iloc[-1]) * 0.92:
        structure += 5.0

    return {
        "recent_high": high60,
        "high52": high52,
        "pull60": pull60,
        "pull52": pull52,
        "prior_uptrend": prior_uptrend,
        "structure_score": min(30.0, structure),
        "daily_macd": daily_macd,
        "four_macd": four_macd,
    }


def _growth_value(df: Any, row: str, column: str = "growth") -> float:
    try:
        if isinstance(df, pd.DataFrame) and row in df.index and column in df.columns:
            return _num(df.loc[row, column]) * 100.0
    except Exception:
        pass
    return 0.0


def _growth_fundamentals(symbol: str, live_price: float) -> dict:
    out = {
        "revenue_growth_forward_pct": 0.0,
        "earnings_growth_forward_pct": 0.0,
        "long_term_growth_pct": 0.0,
        "analyst_target_upside_pct": 0.0,
        "growth_score": 0.0,
    }

    try:
        ticker = yf.Ticker(symbol)

        try:
            out["revenue_growth_forward_pct"] = _growth_value(ticker.get_revenue_estimate(), "+1y")
        except Exception:
            pass
        try:
            out["earnings_growth_forward_pct"] = _growth_value(ticker.get_earnings_estimate(), "+1y")
        except Exception:
            pass
        try:
            ge = ticker.get_growth_estimates()
            if isinstance(ge, pd.DataFrame) and "+5y" in ge.index and "stock" in ge.columns:
                out["long_term_growth_pct"] = _num(ge.loc["+5y", "stock"]) * 100.0
            elif isinstance(ge, pd.DataFrame) and "+1y" in ge.index and "stock" in ge.columns:
                out["long_term_growth_pct"] = _num(ge.loc["+1y", "stock"]) * 100.0
        except Exception:
            pass
        try:
            targets = ticker.get_analyst_price_targets() or {}
            mean_target = _num(targets.get("mean"))
            if mean_target > 0 and live_price > 0:
                out["analyst_target_upside_pct"] = (mean_target / live_price - 1.0) * 100.0
        except Exception:
            pass

        if not any(
            abs(out[k]) > 0
            for k in (
                "revenue_growth_forward_pct",
                "earnings_growth_forward_pct",
                "long_term_growth_pct",
            )
        ):
            try:
                info = ticker.get_info()
                out["revenue_growth_forward_pct"] = _num(info.get("revenueGrowth")) * 100.0
                out["earnings_growth_forward_pct"] = _num(info.get("earningsGrowth")) * 100.0
                target = _num(info.get("targetMeanPrice"))
                if target > 0 and live_price > 0:
                    out["analyst_target_upside_pct"] = (target / live_price - 1.0) * 100.0
            except Exception:
                pass
    except Exception:
        return out

    rg = out["revenue_growth_forward_pct"]
    eg = out["earnings_growth_forward_pct"]
    lg = out["long_term_growth_pct"]
    upside = out["analyst_target_upside_pct"]

    score = 0.0
    score += 7.0 if rg >= 25 else 5.0 if rg >= 15 else 3.0 if rg >= 8 else 0.0
    score += 7.0 if eg >= 30 else 5.0 if eg >= 15 else 3.0 if eg >= 8 else 0.0
    score += 6.0 if lg >= 25 else 4.0 if lg >= 15 else 2.0 if lg >= 8 else 0.0
    score += 5.0 if upside >= 25 else 3.5 if upside >= 15 else 2.0 if upside >= 8 else 0.0
    out["growth_score"] = min(25.0, score)
    return out


def _final_score(metrics: dict, growth: dict, day, four) -> tuple[float, list[str]]:
    dm = metrics["daily_macd"]
    fm = metrics["four_macd"]

    score = metrics["structure_score"]
    score += dm["turn_score"] * 1.75
    score += fm["turn_score"] * 1.75
    score += growth["growth_score"]

    if day.rsi14 <= 55:
        score += 2.0
    if day.adx14 >= 20:
        score += 2.0
    if day.price > day.ema200:
        score += 2.0
    if four.price > four.ema200:
        score += 1.0
    if day.reward_risk >= 1.5:
        score += 2.0
    if four.reward_risk >= 1.2:
        score += 1.0

    # Strong penalties preserve the exact setup requested: negative, but turning up.
    if not dm["upswing"]:
        score -= 14.0
    if not fm["upswing"]:
        score -= 12.0
    if metrics["pull60"] < 3.0:
        score -= 8.0
    if metrics["pull60"] > 30.0:
        score -= 8.0
    if metrics["prior_uptrend"] <= 0:
        score -= 10.0

    reasons: list[str] = []
    if dm["upswing"]:
        reasons.append("Daily MACD negative and curling upward")
    if fm["upswing"]:
        reasons.append("4H MACD negative and curling upward")
    reasons.append(
        f"{metrics['pull60']:.1f}% off 60-day high after {metrics['prior_uptrend']:+.1f}% prior uptrend"
    )
    if growth["revenue_growth_forward_pct"] >= 15:
        reasons.append(f"forward revenue growth {growth['revenue_growth_forward_pct']:.0f}%")
    elif growth["earnings_growth_forward_pct"] >= 15:
        reasons.append(f"forward EPS growth {growth['earnings_growth_forward_pct']:.0f}%")
    if growth["analyst_target_upside_pct"] >= 10:
        reasons.append(f"analyst target upside {growth['analyst_target_upside_pct']:.0f}%")

    return round(max(0.0, min(100.0, score)), 1), reasons


def _pullback_technical_match_level(metrics: dict, day, four, discovery_level: int, config: dict) -> tuple[int, str]:
    dm = metrics["daily_macd"]
    fm = metrics["four_macd"]

    min_pull = float(config.get("pullback_min_from_high_pct", 3.0))
    max_pull = float(config.get("pullback_max_from_high_pct", 30.0))
    min_prior = float(config.get("pullback_min_prior_uptrend_pct", 4.0))
    min_turn = float(config.get("pullback_min_macd_turn_score", 4.0))
    progressive = bool(config.get("pullback_progressive_fallback", True))

    strict_structure = (
        min_pull <= metrics["pull60"] <= max_pull
        and metrics["prior_uptrend"] >= min_prior
        and dm["turn_score"] >= min_turn
        and fm["turn_score"] >= min_turn
    )
    strict_macd = True
    if bool(config.get("pullback_strict_macd_match", True)):
        strict_macd = (
            dm["upswing"] and fm["upswing"]
            and dm["depth"] <= -0.12
            and fm["depth"] <= -0.08
        )

    if strict_structure and strict_macd:
        technical_level = 0
        note = "Meets the original V11 pullback + Daily/4H MACD reversal rules."
    elif progressive and (
        max(1.0, min_pull - 2.0) <= metrics["pull60"] <= max_pull + 7.0
        and metrics["prior_uptrend"] >= min_prior - 2.0
        and dm["turn_score"] >= max(2.5, min_turn - 1.25)
        and fm["turn_score"] >= max(2.5, min_turn - 1.25)
        and dm["macd"] < 0
        and fm["macd"] < 0
        and (dm["upswing"] or fm["upswing"])
    ):
        technical_level = 1
        note = "Near match: both MACDs remain negative and at least one timeframe has the full upswing, while the other is improving."
    elif progressive and (
        max(0.5, min_pull - 3.0) <= metrics["pull60"] <= max_pull + 15.0
        and metrics["prior_uptrend"] >= min_prior - 5.0
        and dm["turn_score"] >= max(1.5, min_turn - 2.25)
        and fm["turn_score"] >= max(1.5, min_turn - 2.25)
        and (dm["macd"] < 0 or fm["macd"] < 0)
        and (dm["upswing"] or fm["upswing"] or dm["turn_score"] >= 3.0 or fm["turn_score"] >= 3.0)
        and (day.score >= 3.75 or four.score >= 3.75)
    ):
        technical_level = 2
        note = "Relaxed match: pullback/uptrend remains plausible, but one MACD or timeframe confirmation is weaker than ideal."
    elif progressive and (
        metrics["pull60"] <= max_pull + 25.0
        and metrics["prior_uptrend"] >= -8.0
        and (
            dm["turn_score"] >= 1.0
            or fm["turn_score"] >= 1.0
            or day.score >= 4.0
            or four.score >= 4.0
        )
    ):
        technical_level = 3
        note = "Fallback match: resembles the growth-pullback setup but misses several strict reversal requirements."
    elif progressive and (
        metrics["structure_score"] >= 3.0
        or day.score >= 3.0
        or four.score >= 3.0
    ):
        technical_level = 4
        note = "Closest available analyzed pullback candidate; strict MACD reversal evidence is limited."
    else:
        return 99, "Outside fallback envelope."

    level = max(int(discovery_level), technical_level)
    if discovery_level > technical_level:
        note += f" Discovery liquidity/day-move filters required relaxation level {discovery_level}."
    return level, note


def _growth_match_level(growth: dict, config: dict) -> tuple[int, str]:
    min_growth = float(config.get("pullback_min_growth_score", 6.0))
    score = float(growth.get("growth_score", 0.0))
    fields = [
        growth.get("revenue_growth_forward_pct", 0.0),
        growth.get("earnings_growth_forward_pct", 0.0),
        growth.get("long_term_growth_pct", 0.0),
        growth.get("analyst_target_upside_pct", 0.0),
    ]
    coverage = sum(1 for x in fields if abs(float(x or 0.0)) >= 0.01)

    if score >= min_growth:
        return 0, "Growth data meets the strict minimum."
    if score >= max(4.0, min_growth - 2.0):
        return 1, "Growth is slightly below the strict threshold."
    if score >= max(2.0, min_growth - 4.0):
        return 2, "Growth evidence is moderate rather than strong."
    if score >= 0.5:
        return 3, "Growth evidence is weak but not absent."
    if coverage == 0:
        return 4, "Yahoo returned little/no analyst growth data; treated as unknown rather than automatically bad."
    return 4, "Growth data is currently weak relative to the preferred setup."


def _pullback_fit_pct(level: int, final_score: float, growth_score: float) -> float:
    base = {0: 100.0, 1: 87.0, 2: 73.0, 3: 58.0, 4: 44.0}.get(level, 35.0)
    boost = (float(final_score) - 60.0) * 0.10 + min(3.0, float(growth_score) * 0.08)
    return round(max(35.0, min(100.0, base + boost)), 1)


def scan_growth_pullbacks(config: dict) -> PullbackScanResult:
    candidates, notes = discover_pullback_candidates(config)
    symbols = [x["symbol"] for x in candidates]
    meta = {x["symbol"]: x for x in candidates}

    if not symbols:
        return PullbackScanResult(
            timestamp=datetime.now(NY).isoformat(timespec="seconds"),
            market=str(config.get("scanner_market", "US")),
            candidate_count=0,
            technically_qualified_count=0,
            fundamentally_analyzed_count=0,
            top5=[],
            notes=notes + ["No pullback candidates returned even after progressive discovery widening."],
            diagnostics={
                "market_phase": _market_phase(),
                "discovered": 0,
                "daily_valid": 0,
                "hourly_valid": 0,
                "four_hour_valid": 0,
                "metrics_valid": 0,
                "technical_candidates": 0,
                "fundamental_analyzed": 0,
                "hourly_period": "58d start/end → 1mo fallback",
            },
        )

    try:
        daily_batch = yf.download(
            symbols,
            period="18mo",
            interval="1d",
            auto_adjust=True,
            progress=False,
            threads=True,
            group_by="ticker",
        )
    except Exception as exc:
        daily_batch = pd.DataFrame()
        notes.append(f"Pullback daily batch failed: {type(exc).__name__}")

    hourly_batch, hourly_source, hourly_errors = _download_hourly_batch(symbols)
    for err in hourly_errors:
        notes.append(f"Pullback hourly data attempt: {err}")

    technical: list[tuple] = []
    quote_ts = datetime.now(NY).isoformat(timespec="seconds")
    diag = {
        "market_phase": _market_phase(),
        "discovered": len(candidates),
        "daily_batch_empty": bool(daily_batch is None or daily_batch.empty),
        "hourly_batch_empty": bool(hourly_batch is None or hourly_batch.empty),
        "daily_valid": 0,
        "hourly_valid": 0,
        "four_hour_valid": 0,
        "metrics_valid": 0,
        "technical_candidates": 0,
        "fundamental_analyzed": 0,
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
        if len(d) >= 220:
            diag["daily_valid"] += 1
        if len(h) >= 80:
            diag["hourly_valid"] += 1
        if len(d) < 220 or len(h) < 80:
            continue

        item = meta[symbol]
        live_price = item.get("price") or float(d["Close"].iloc[-1])

        try:
            d_mark, _ = _mark_live_price(d, live_price, quote_ts, "1D")
            four_df = _resample_4h(h)
            diag["four_hour_bar_counts"].append(int(len(four_df)))
            if len(four_df) < 35:
                continue
            diag["four_hour_valid"] += 1
            four_mark, _ = _mark_live_price(four_df, live_price, quote_ts, "4h")
            day = _score_frame(d_mark, "1D", "Growth pullback scanner")
            four = _score_frame(four_mark, "4h", "Growth pullback scanner")
            metrics = _technical_metrics(d_mark, four_mark, float(live_price))
        except Exception as exc:
            diag["four_hour_score_failures"] += 1
            if len(diag["score_errors"]) < 5:
                diag["score_errors"].append(f"{symbol}: {type(exc).__name__}: {exc}")
            continue

        if not metrics:
            continue
        diag["metrics_valid"] += 1

        dm = metrics["daily_macd"]
        fm = metrics["four_macd"]
        tech_pre_score = (
            metrics["structure_score"]
            + dm["turn_score"] * 1.75
            + fm["turn_score"] * 1.75
            + max(0.0, 8.0 - abs(day.rsi14 - 45.0) / 5.0)
        )

        technical_level, technical_note = _pullback_technical_match_level(
            metrics, day, four, int(item.get("_discovery_level", 0)), config
        )
        if technical_level >= 99:
            continue

        technical.append(
            (technical_level, -tech_pre_score, symbol, float(live_price), day, four, metrics, technical_note)
        )
        diag["technical_candidates"] += 1

    # Strict technical matches first, then closest technical fallbacks.
    technical.sort(key=lambda x: (x[0], x[1]))

    max_fundamental = max(
        int(config.get("pullback_fundamental_limit", 12)),
        int(config.get("pullback_fundamental_fallback_limit", 30)),
    )
    max_fundamental = max(5, min(40, max_fundamental))

    results: list[PullbackOpportunity] = []
    analyzed = 0

    for tech_level, _, symbol, live_price, day, four, metrics, technical_note in technical[:max_fundamental]:
        growth = _growth_fundamentals(symbol, live_price)
        analyzed += 1
        diag["fundamental_analyzed"] += 1
        growth_level, growth_note = _growth_match_level(growth, config)

        overall_level = max(int(tech_level), int(growth_level))
        if not bool(config.get("pullback_progressive_fallback", True)) and overall_level > 0:
            continue

        final_score, reasons = _final_score(metrics, growth, day, four)
        item = meta[symbol]
        dm = metrics["daily_macd"]
        fm = metrics["four_macd"]

        labels = {
            0: "STRICT MATCH",
            1: "NEAR MATCH",
            2: "RELAXED MATCH",
            3: "FALLBACK MATCH",
            4: "CLOSEST AVAILABLE",
        }
        fit = _pullback_fit_pct(overall_level, final_score, growth["growth_score"])
        relaxation_note = (
            f"{labels.get(overall_level, 'FALLBACK')} — {technical_note} {growth_note}"
        )

        if overall_level > 0:
            reasons.insert(0, relaxation_note)

        trade_plan = build_daily_swing_plan(day, four, "growth_pullback").to_dict()

        results.append(
            PullbackOpportunity(
                rank=0,
                ticker=symbol,
                name=item.get("name", symbol),
                price=round(live_price, 4),
                pullback_score=final_score,
                recent_high=round(metrics["recent_high"], 4),
                pullback_from_recent_high_pct=round(metrics["pull60"], 2),
                high_52w=round(metrics["high52"], 4),
                pullback_from_52w_high_pct=round(metrics["pull52"], 2),
                prior_uptrend_pct=round(metrics["prior_uptrend"], 2),
                daily_macd=round(dm["macd"], 4),
                daily_macd_hist=round(dm["hist"], 4),
                daily_macd_turn_score=round(dm["turn_score"], 1),
                four_hour_macd=round(fm["macd"], 4),
                four_hour_macd_hist=round(fm["hist"], 4),
                four_hour_macd_turn_score=round(fm["turn_score"], 1),
                revenue_growth_forward_pct=round(growth["revenue_growth_forward_pct"], 1),
                earnings_growth_forward_pct=round(growth["earnings_growth_forward_pct"], 1),
                long_term_growth_pct=round(growth["long_term_growth_pct"], 1),
                analyst_target_upside_pct=round(growth["analyst_target_upside_pct"], 1),
                growth_score=round(growth["growth_score"], 1),
                daily_score=day.score,
                four_hour_score=four.score,
                rsi14=day.rsi14,
                adx14=day.adx14,
                market_cap=float(item.get("market_cap", 0.0)),
                reason=" · ".join(reasons[:6]),
                trade_plan=trade_plan,
                match_level=overall_level,
                match_label=labels[overall_level],
                criteria_fit_pct=fit,
                relaxation_note=relaxation_note,
            )
        )

    # Tier first, then original pullback score.
    results.sort(key=lambda x: (x.match_level, -x.pullback_score))

    target = max(1, min(5, int(config.get("pullback_target_count", 5))))
    top5 = results[:target]
    for idx, result in enumerate(top5, start=1):
        result.rank = idx

    if top5:
        highest_level = max(x.match_level for x in top5)
        level_names = {
            0: "strict",
            1: "near-match",
            2: "relaxed",
            3: "fallback",
            4: "closest-available",
        }
        notes.append(
            f"Growth Pullback Top {len(top5)} filled through {level_names.get(highest_level, 'fallback')} tier. "
            "Strict matches always rank ahead of widened matches."
        )
    if len(top5) < target:
        notes.append(
            f"Only {len(top5)} analyzable growth-pullback candidates were available after all fallback tiers; "
            f"target was {target}. This usually means missing chart/fundamental data rather than an overly strict filter."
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

    if diag["daily_batch_empty"]:
        notes.append("DIAGNOSTIC: Yahoo returned an empty daily batch.")
    elif diag["daily_valid"] == 0 and len(candidates):
        notes.append("DIAGNOSTIC: Candidates were discovered, but none had >=220 usable daily bars.")

    if diag["hourly_batch_empty"]:
        notes.append(f"DIAGNOSTIC: Yahoo hourly batch failed after explicit 58-day start/end and 1mo fallback. Source={hourly_source}.")
    elif diag["hourly_valid"] == 0 and len(candidates):
        notes.append(f"DIAGNOSTIC: Candidates were discovered, but none had >=80 usable 1-hour bars even after per-ticker repair. Repairs={diag['single_hourly_repairs']}, failures={diag['single_hourly_failures']}.")
    elif diag["four_hour_valid"] == 0 and diag["hourly_valid"] > 0:
        notes.append("DIAGNOSTIC: 1-hour data loaded, but no candidate produced enough 4-hour bars.")
    elif diag["metrics_valid"] == 0 and diag["four_hour_valid"] > 0:
        notes.append("DIAGNOSTIC: Daily/4H data exists, but pullback/MACD metrics could not be calculated.")
    elif diag["technical_candidates"] == 0 and diag["metrics_valid"] > 0:
        notes.append("DIAGNOSTIC: Data is valid; no candidate passed even the broad pullback fallback envelope.")
    elif diag["fundamental_analyzed"] == 0 and diag["technical_candidates"] > 0:
        notes.append("DIAGNOSTIC: Technical candidates exist, but no fundamental-growth analysis completed.")

    return PullbackScanResult(
        timestamp=datetime.now(NY).isoformat(timespec="seconds"),
        market=str(config.get("scanner_market", "US")),
        candidate_count=len(candidates),
        technically_qualified_count=len(technical),
        fundamentally_analyzed_count=analyzed,
        top5=top5,
        notes=notes,
        diagnostics=diag,
    )

