
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import market_data as yf

from swing_engine import _adx, _atr, _flat, _rsi, analyze_ticker

NY = ZoneInfo("America/New_York")

TIMEFRAME_ORDER = ["1m", "15m", "30m", "1h", "4h", "1D", "1W"]

TIMEFRAME_SPECS = {
    "1m":  {"period": "7d",  "interval": "1m",  "prepost": True,  "minutes": 1},
    "15m": {"period": "1mo", "interval": "15m", "prepost": True,  "minutes": 15},
    "30m": {"period": "1mo", "interval": "30m", "prepost": True,  "minutes": 30},
    "1h":  {"period": "1y",  "interval": "1h",  "prepost": True,  "minutes": 60},
    "4h":  {"period": "1y",  "interval": "1h",  "prepost": True,  "minutes": 240},
    "1D":  {"period": "2y",  "interval": "1d",  "prepost": False, "minutes": 1440},
    "1W":  {"period": "10y", "interval": "1wk", "prepost": False, "minutes": 10080},
}

ALIGNMENT_WEIGHTS = {
    "1m": 0.5,
    "15m": 1.0,
    "30m": 1.0,
    "1h": 1.5,
    "4h": 2.0,
    "1D": 3.0,
    "1W": 3.0,
}


@dataclass
class TimeframeResult:
    timeframe: str
    timestamp: str
    price: float
    score: float
    signal: str
    rsi2: float
    rsi14: float
    macd: float
    macd_signal: float
    macd_hist: float
    adx14: float
    plus_di: float
    minus_di: float
    atr: float
    atr_pct: float
    ema20: float
    ema50: float
    ema200: float
    price_vs_ema20_pct: float
    price_vs_ema50_pct: float
    price_vs_ema200_pct: float
    completed_bar_rvol: float
    support20: float
    resistance20: float
    reward_risk: float
    short_trend: float
    intermediate_trend: float
    momentum: float
    strength: float
    volume_score: float
    entry_location: float
    bars: int
    coverage: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MultiTimeframeResult:
    ticker: str
    timestamp: str
    market_session: str
    live_price: float
    live_source: str
    live_available: bool
    base_swing_score: float
    base_swing_status: str
    alignment_score: float
    alignment_label: str
    bullish_timeframes: int
    strong_timeframes: int
    bearish_timeframes: int
    timeframes: list[TimeframeResult]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["timeframes"] = [x.to_dict() for x in self.timeframes]
        return d


def _download_tf(ticker: str, period: str, interval: str, prepost: bool) -> pd.DataFrame:
    # Yahoo intraday history is limited to the recent window. Use explicit
    # start/end dates for 1H instead of asking for a 1-year intraday period.
    if interval == "1h":
        end = datetime.now(NY)
        start = end - timedelta(days=58)
        try:
            df = yf.download(
                ticker,
                start=start,
                end=end,
                interval=interval,
                auto_adjust=True,
                progress=False,
                threads=False,
                prepost=prepost,
            )
        except Exception:
            df = pd.DataFrame()
        if df is None or df.empty:
            df = yf.download(
                ticker,
                period="1mo",
                interval=interval,
                auto_adjust=True,
                progress=False,
                threads=False,
                prepost=prepost,
            )
        return _flat(df, ticker)

    df = yf.download(
        ticker,
        period=period,
        interval=interval,
        auto_adjust=True,
        progress=False,
        threads=False,
        prepost=prepost,
    )
    return _flat(df, ticker)


def _ensure_datetime_index(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    idx = pd.DatetimeIndex(out.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    out.index = idx.tz_convert(NY)
    return out


def _resample_4h(df_1h: pd.DataFrame) -> pd.DataFrame:
    if df_1h.empty:
        return df_1h
    x = _ensure_datetime_index(df_1h)
    agg = {
        "Open": "first",
        "High": "max",
        "Low": "min",
        "Close": "last",
        "Volume": "sum",
    }
    return (
        x[["Open", "High", "Low", "Close", "Volume"]]
        .resample("4h", origin="start_day", offset="4h")
        .agg(agg)
        .dropna(subset=["Open", "High", "Low", "Close"])
    )


def _mark_live_price(
    df: pd.DataFrame,
    live_price: float,
    quote_timestamp: str,
    timeframe: str,
) -> tuple[pd.DataFrame, str]:
    if df.empty:
        return df, "NO DATA"

    out = df.copy()
    quote_ts = pd.Timestamp(quote_timestamp) if quote_timestamp else pd.Timestamp.now(tz=NY)
    if quote_ts.tzinfo is None:
        quote_ts = quote_ts.tz_localize(NY)
    else:
        quote_ts = quote_ts.tz_convert(NY)

    if timeframe in ("1D", "1W"):
        last_ts = pd.Timestamp(out.index[-1])
        if last_ts.tzinfo is None:
            last_local = last_ts.tz_localize(NY)
        else:
            last_local = last_ts.tz_convert(NY)

        append_new = False
        if timeframe == "1D":
            append_new = quote_ts.date() > last_local.date()
        else:
            q_week = quote_ts.tz_localize(None).to_period("W-FRI")
            l_week = last_local.tz_localize(None).to_period("W-FRI")
            append_new = q_week != l_week

        if append_new:
            out.loc[quote_ts, ["Open", "High", "Low", "Close", "Volume"]] = [
                live_price, live_price, live_price, live_price, 0.0
            ]
            out = out.sort_index()
            return out, "LIVE MARK · new current bar"

        pos = -1
        out.iloc[pos, out.columns.get_loc("Close")] = live_price
        out.iloc[pos, out.columns.get_loc("High")] = max(float(out["High"].iloc[pos]), live_price)
        out.iloc[pos, out.columns.get_loc("Low")] = min(float(out["Low"].iloc[pos]), live_price)
        return out, "LIVE MARK"

    out = _ensure_datetime_index(out)
    latest_ts = out.index[-1]
    minutes = TIMEFRAME_SPECS[timeframe]["minutes"]
    gap_minutes = max(0.0, (quote_ts - latest_ts).total_seconds() / 60.0)

    if gap_minutes > max(1.5, minutes * 0.60):
        out.loc[quote_ts, ["Open", "High", "Low", "Close", "Volume"]] = [
            live_price, live_price, live_price, live_price, 0.0
        ]
        out = out.sort_index()
        return out, "LIVE MARK · latest price appended"

    pos = -1
    out.iloc[pos, out.columns.get_loc("Close")] = live_price
    out.iloc[pos, out.columns.get_loc("High")] = max(float(out["High"].iloc[pos]), live_price)
    out.iloc[pos, out.columns.get_loc("Low")] = min(float(out["Low"].iloc[pos]), live_price)
    return out, "LIVE MARK"


def _signal(score: float) -> str:
    if score >= 9.5:
        return "STRONG BULL"
    if score >= 7.5:
        return "BULLISH"
    if score >= 5.0:
        return "MIXED"
    if score >= 3.0:
        return "BEARISH"
    return "STRONG BEAR"


def _safe_float(v, default=0.0) -> float:
    try:
        x = float(v)
        return x if np.isfinite(x) else default
    except Exception:
        return default


def _score_frame(df: pd.DataFrame, timeframe: str, coverage: str) -> TimeframeResult:
    x = df.dropna(subset=["Open", "High", "Low", "Close"]).copy()

    # MACD(12,26,9), RSI14 and ADX14 can be used with ~35 bars.
    # The 4H scanner sometimes has only 35-59 bars when Yahoo falls back to
    # a 1-month intraday history. Other timeframes retain the 60-bar minimum.
    min_bars = 35 if timeframe == "4h" else 60
    if len(x) < min_bars:
        raise RuntimeError(f"{timeframe}: only {len(x)} usable bars returned; need {min_bars}.")

    x = x.tail(2500).copy()
    close = x["Close"].astype(float)
    volume = x["Volume"].fillna(0).astype(float)

    x["EMA20"] = close.ewm(span=20, adjust=False).mean()
    x["EMA50"] = close.ewm(span=50, adjust=False).mean()
    x["EMA200"] = close.ewm(span=200, adjust=False).mean()
    x["RSI2"] = _rsi(close, 2)
    x["RSI14"] = _rsi(close, 14)

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    x["MACD"] = ema12 - ema26
    x["MACD_SIGNAL"] = x["MACD"].ewm(span=9, adjust=False).mean()
    x["MACD_HIST"] = x["MACD"] - x["MACD_SIGNAL"]

    x["ATR14"] = _atr(x, 14)
    adx, plus_di, minus_di = _adx(x, 14)
    x["ADX14"] = adx
    x["PLUS_DI"] = plus_di
    x["MINUS_DI"] = minus_di

    last = x.iloc[-1]
    live_price = _safe_float(last["Close"])

    completed_pos = -2 if len(x) >= 23 else -1
    completed_volume = _safe_float(volume.iloc[completed_pos])
    if len(volume) >= 23:
        vol_window = volume.iloc[-22:-2] if completed_pos == -2 else volume.iloc[-21:-1]
    else:
        vol_window = volume.iloc[:-1]
    avg_vol20 = _safe_float(vol_window.mean(), 0.0)
    rvol = completed_volume / avg_vol20 if avg_vol20 > 0 else 0.0

    prior = x.iloc[-21:-1] if len(x) >= 21 else x.iloc[:-1]

    atr = _safe_float(last["ATR14"])
    # Use the nearest *credible* support/resistance rather than blindly taking
    # the 20-bar extremes. Ancient extremes can make major-timeframe R:R
    # meaningless even though the math remains formally positive.
    tf_risk_mult = {"1m": 5.0, "15m": 4.5, "30m": 4.2, "1h": 3.2, "4h": 3.6, "1D": 4.2, "1W": 5.0}.get(timeframe, 4.0)
    tf_pct_cap = {"1m": .03, "15m": .05, "30m": .06, "1h": .085, "4h": .13, "1D": .22, "1W": .30}.get(timeframe, .10)
    max_struct_dist = min(max(atr * tf_risk_mult, live_price * .003), live_price * tf_pct_cap) if live_price > 0 else atr * tf_risk_mult
    lows = pd.to_numeric(prior.get("Low"), errors="coerce").dropna().astype(float) if not prior.empty else pd.Series(dtype=float)
    highs = pd.to_numeric(prior.get("High"), errors="coerce").dropna().astype(float) if not prior.empty else pd.Series(dtype=float)
    support_candidates = [v for v in lows.tolist() if 0 < v < live_price and (live_price-v) <= max_struct_dist]
    resistance_candidates = [v for v in highs.tolist() if v > live_price and (v-live_price) <= max_struct_dist * 1.5]
    support20 = max(support_candidates) if support_candidates else _safe_float(prior["Low"].min(), live_price)
    resistance20 = min(resistance_candidates) if resistance_candidates else _safe_float(prior["High"].max(), live_price)

    stop = support20 - 0.25 * atr
    raw_risk = live_price - stop
    risk = raw_risk if raw_risk > 0 and raw_risk <= max_struct_dist * 1.25 else 0.0
    reward = resistance20 - live_price if resistance20 > live_price else 0.0
    rr = reward / risk if risk > 0 and reward > 0 else 0.0
    # Keep the displayed value useful as a location metric rather than allowing
    # an outlier resistance to create a huge, false sense of precision.
    rr = min(rr, 10.0)

    short = 0.0
    short += 0.75 if live_price > _safe_float(last["EMA20"]) else 0
    short += 0.75 if _safe_float(last["EMA20"]) > _safe_float(last["EMA50"]) else 0
    short += 0.50 if len(x) >= 6 and _safe_float(last["EMA20"]) > _safe_float(x["EMA20"].iloc[-6]) else 0

    intermediate = 0.0

    # Do not award long-EMA points until those EMAs have enough actual bars to
    # be reasonably warmed up. This is especially important for limited 4H history.
    if len(x) >= 50:
        intermediate += 0.50 if live_price > _safe_float(last["EMA50"]) else 0
        intermediate += 0.50 if len(x) >= 60 and _safe_float(last["EMA50"]) > _safe_float(x["EMA50"].iloc[-11]) else 0

    if len(x) >= 200:
        intermediate += 0.50 if _safe_float(last["EMA50"]) > _safe_float(last["EMA200"]) else 0
        intermediate += 0.50 if live_price > _safe_float(last["EMA200"]) else 0

    momentum = 0.0
    rsi14 = _safe_float(last["RSI14"])
    rsi2 = _safe_float(last["RSI2"])
    if 45 <= rsi14 <= 68:
        momentum += 0.75
    elif 40 <= rsi14 <= 75:
        momentum += 0.50
    elif 35 <= rsi14 <= 80:
        momentum += 0.25
    momentum += 0.50 if _safe_float(last["MACD"]) > _safe_float(last["MACD_SIGNAL"]) else 0
    momentum += 0.50 if len(x) >= 4 and _safe_float(last["MACD_HIST"]) > _safe_float(x["MACD_HIST"].iloc[-4]) else 0
    if 5 <= rsi2 <= 35:
        momentum += 0.25
    elif 35 < rsi2 <= 70:
        momentum += 0.15

    strength = 0.0
    adx14 = _safe_float(last["ADX14"])
    if adx14 >= 25:
        strength += 1.00
    elif adx14 >= 20:
        strength += 0.75
    elif adx14 >= 15:
        strength += 0.25
    strength += 0.75 if _safe_float(last["PLUS_DI"]) > _safe_float(last["MINUS_DI"]) else 0
    strength += 0.25 if len(x) >= 4 and adx14 > _safe_float(x["ADX14"].iloc[-4]) else 0

    volume_score = 0.0
    if rvol >= 1.5:
        volume_score += 1.00
    elif rvol >= 1.1:
        volume_score += 0.75
    elif rvol >= 0.8:
        volume_score += 0.50
    elif rvol >= 0.6:
        volume_score += 0.25

    if len(x) >= 4:
        cp = len(x) - 2
        prevp = max(0, cp - 1)
        if _safe_float(x["Close"].iloc[cp]) > _safe_float(x["Close"].iloc[prevp]) and rvol >= 1.0:
            volume_score += 0.50
        obv_dir = np.sign(close.diff()).fillna(0)
        obv = (obv_dir * volume).fillna(0).cumsum()
        obv_ref_pos = -2 if len(obv) >= 7 else -1
        back_pos = max(-len(obv), obv_ref_pos - 5)
        if _safe_float(obv.iloc[obv_ref_pos]) > _safe_float(obv.iloc[back_pos]):
            volume_score += 0.50

    entry = 0.0
    ema20 = _safe_float(last["EMA20"], live_price)
    dist_pct = abs(live_price - ema20) / max(0.01, ema20) * 100
    if dist_pct <= 3:
        entry += 0.75
    elif dist_pct <= 6:
        entry += 0.50
    elif dist_pct <= 10:
        entry += 0.25

    atr_dist = (live_price - ema20) / max(0.01, atr)
    if -0.5 <= atr_dist <= 1.5:
        entry += 0.50
    elif -1.0 <= atr_dist <= 2.5:
        entry += 0.25

    if rr >= 2.0:
        entry += 0.75
    elif rr >= 1.5:
        entry += 0.50
    elif rr >= 1.0:
        entry += 0.25

    score = round(min(12.0, short + intermediate + momentum + strength + volume_score + entry), 2)

    def pct_vs(level: float) -> float:
        return ((live_price / level) - 1.0) * 100 if level else 0.0

    try:
        timestamp = pd.Timestamp(x.index[-1]).isoformat()
    except Exception:
        timestamp = str(x.index[-1])

    if timeframe == "4h" and len(x) < 60:
        coverage = f"{coverage} · LIMITED 4H HISTORY ({len(x)} bars)"
    elif timeframe == "4h" and len(x) < 200:
        coverage = f"{coverage} · EMA200 NOT FULLY WARMED ({len(x)} bars)"

    return TimeframeResult(
        timeframe=timeframe,
        timestamp=timestamp,
        price=round(live_price, 4),
        score=score,
        signal=_signal(score),
        rsi2=round(rsi2, 2),
        rsi14=round(rsi14, 2),
        macd=round(_safe_float(last["MACD"]), 4),
        macd_signal=round(_safe_float(last["MACD_SIGNAL"]), 4),
        macd_hist=round(_safe_float(last["MACD_HIST"]), 4),
        adx14=round(adx14, 2),
        plus_di=round(_safe_float(last["PLUS_DI"]), 2),
        minus_di=round(_safe_float(last["MINUS_DI"]), 2),
        atr=round(atr, 4),
        atr_pct=round((atr / live_price) * 100, 2) if live_price else 0.0,
        ema20=round(ema20, 4),
        ema50=round(_safe_float(last["EMA50"]), 4),
        ema200=round(_safe_float(last["EMA200"]), 4),
        price_vs_ema20_pct=round(pct_vs(ema20), 2),
        price_vs_ema50_pct=round(pct_vs(_safe_float(last["EMA50"])), 2),
        price_vs_ema200_pct=round(pct_vs(_safe_float(last["EMA200"])), 2),
        completed_bar_rvol=round(rvol, 2),
        support20=round(support20, 4),
        resistance20=round(resistance20, 4),
        reward_risk=round(rr, 2),
        short_trend=round(short, 2),
        intermediate_trend=round(intermediate, 2),
        momentum=round(momentum, 2),
        strength=round(strength, 2),
        volume_score=round(volume_score, 2),
        entry_location=round(entry, 2),
        bars=len(x),
        coverage=coverage,
    )


def _alignment_label(score: float) -> str:
    if score >= 80:
        return "STRONG BULLISH ALIGNMENT"
    if score >= 68:
        return "BULLISH ALIGNMENT"
    if score >= 56:
        return "MIXED-BULLISH"
    if score >= 44:
        return "MIXED"
    if score >= 32:
        return "BEARISH ALIGNMENT"
    return "STRONG BEARISH ALIGNMENT"


def analyze_timeframes(
    ticker: str,
    config: dict | None = None,
    secrets: dict | None = None,
    current_price_override: float | None = None,
    current_price_source: str | None = None,
) -> MultiTimeframeResult:
    config = dict(config or {})
    ticker = ticker.upper().strip()
    try:
        override = float(current_price_override or 0)
    except Exception:
        override = 0.0
    if override > 0:
        config["current_price_override"] = override
        config["current_price_source_override"] = str(current_price_source or "Manual/current-price override")

    base = analyze_ticker(ticker, config=config, secrets=secrets)

    raw = {}
    errors = {}
    download_jobs = {
        "1m": ("7d", "1m", True),
        "15m": ("1mo", "15m", True),
        "30m": ("1mo", "30m", True),
        "1h": ("1y", "1h", True),
        "1D": ("2y", "1d", False),
        "1W": ("10y", "1wk", False),
    }

    for key, (period, interval, prepost) in download_jobs.items():
        try:
            raw[key] = _download_tf(ticker, period, interval, prepost)
        except Exception as exc:
            errors[key] = str(exc)
            raw[key] = pd.DataFrame()

    raw["4h"] = _resample_4h(raw.get("1h", pd.DataFrame()))

    results = []
    for tf in TIMEFRAME_ORDER:
        frame = raw.get(tf, pd.DataFrame())
        if frame.empty:
            continue
        try:
            marked, coverage = _mark_live_price(frame, base.price, base.quote_timestamp, tf)
            if base.market_session == "OVERNIGHT" and tf in ("1m", "15m", "30m", "1h", "4h"):
                if "Tiingo BOATS" in base.data_source:
                    coverage += " · overnight latest-price mark"
                else:
                    coverage += " · overnight feed unavailable/stale"
            if tf == "4h":
                coverage += " · synthesized from Yahoo 1h bars"
            results.append(_score_frame(marked, tf, coverage))
        except Exception as exc:
            errors[tf] = str(exc)

    if not results:
        detail = "; ".join(f"{k}: {v}" for k, v in errors.items())
        raise RuntimeError(f"No timeframe results available for {ticker}. {detail}")

    weighted_sum = 0.0
    weight_total = 0.0
    for r in results:
        w = ALIGNMENT_WEIGHTS.get(r.timeframe, 1.0)
        weighted_sum += (r.score / 12.0) * 100.0 * w
        weight_total += w

    alignment = round(weighted_sum / weight_total, 1) if weight_total else 0.0

    return MultiTimeframeResult(
        ticker=ticker,
        timestamp=datetime.now(NY).isoformat(timespec="seconds"),
        market_session=base.market_session,
        live_price=base.price,
        live_source=base.data_source,
        live_available=base.live_available,
        base_swing_score=base.score,
        base_swing_status=base.status,
        alignment_score=alignment,
        alignment_label=_alignment_label(alignment),
        bullish_timeframes=sum(1 for r in results if r.score >= 7.5),
        strong_timeframes=sum(1 for r in results if r.score >= 9.5),
        bearish_timeframes=sum(1 for r in results if r.score < 5.0),
        timeframes=results,
    )
