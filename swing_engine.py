
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo
import json

import numpy as np
import pandas as pd
import requests
import market_data as yf

NY = ZoneInfo("America/New_York")


@dataclass
class SwingResult:
    ticker: str
    timestamp: str
    quote_timestamp: str
    price: float
    regular_close: float
    session_change_pct: float
    score: float
    status: str
    market_session: str
    data_source: str
    live_available: bool
    quote_age_minutes: float
    rsi2: float
    rsi14: float
    macd: float
    macd_signal: float
    macd_hist: float
    adx14: float
    plus_di: float
    minus_di: float
    atr14: float
    atr_pct: float
    ema20: float
    ema50: float
    ema200: float
    avg_volume20: float
    current_volume: float
    projected_rvol: float
    volume_basis: str
    support20: float
    resistance20: float
    reward_risk: float
    short_trend: float
    intermediate_trend: float
    momentum: float
    strength: float
    volume_score: float
    entry_location: float
    data_note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_secrets(base: Path | None = None) -> dict:
    base = base or Path(__file__).resolve().parent
    path = base / "data" / "secrets.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def market_session(now: datetime | None = None) -> str:
    now = (now or datetime.now(NY)).astimezone(NY)
    wd = now.weekday()
    t = now.time()
    t0400 = datetime.strptime("04:00", "%H:%M").time()
    t0930 = datetime.strptime("09:30", "%H:%M").time()
    t1600 = datetime.strptime("16:00", "%H:%M").time()
    t2000 = datetime.strptime("20:00", "%H:%M").time()

    if wd == 5:
        return "MARKET CLOSED"
    if wd == 6:
        return "OVERNIGHT" if t >= t2000 else "MARKET CLOSED"

    if wd == 4:
        if t < t0400:
            return "OVERNIGHT"
        if t < t0930:
            return "PRE-MARKET"
        if t < t1600:
            return "REGULAR"
        if t < t2000:
            return "POST-MARKET"
        return "MARKET CLOSED"

    if t < t0400:
        return "OVERNIGHT"
    if t < t0930:
        return "PRE-MARKET"
    if t < t1600:
        return "REGULAR"
    if t < t2000:
        return "POST-MARKET"
    return "OVERNIGHT"


def _flat(df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        levels = [list(map(str, out.columns.get_level_values(i))) for i in range(out.columns.nlevels)]
        if ticker in levels[-1]:
            try:
                out = out.xs(ticker, axis=1, level=-1, drop_level=True)
            except Exception:
                out.columns = out.columns.get_level_values(0)
        else:
            out.columns = out.columns.get_level_values(0)
    out.columns = [str(c).title() for c in out.columns]
    return out


def _download(ticker: str, period: str, interval: str, prepost: bool = False) -> pd.DataFrame:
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


def _to_ny_index(df: pd.DataFrame) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(df.index)
    if idx.tz is None:
        return idx.tz_localize("UTC").tz_convert(NY)
    return idx.tz_convert(NY)


def _rsi(close: pd.Series, period: int) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    return rsi.fillna(100).clip(0, 100)


def _atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    prev_close = df["Close"].shift(1)
    tr = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - prev_close).abs(),
            (df["Low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def _adx(df: pd.DataFrame, period: int = 14):
    high, low, close = df["High"], df["Low"], df["Close"]
    up = high.diff()
    down = -low.diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)

    atr = _atr(df, period)
    plus_sm = plus_dm.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    minus_sm = minus_dm.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()

    plus_di = 100 * plus_sm / atr.replace(0, np.nan)
    minus_di = 100 * minus_sm / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = dx.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    return adx, plus_di, minus_di


def _latest_yahoo_bar(intra: pd.DataFrame) -> tuple[float | None, datetime | None]:
    if intra is None or intra.empty:
        return None, None
    x = intra.dropna(subset=["Close"])
    if x.empty:
        return None, None
    idx_ny = _to_ny_index(x)
    return float(x["Close"].iloc[-1]), idx_ny[-1].to_pydatetime()


def _regular_intraday(intra: pd.DataFrame, day) -> pd.DataFrame:
    if intra is None or intra.empty:
        return pd.DataFrame()
    x = intra.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    if x.empty:
        return x
    x["_ny"] = _to_ny_index(x)
    return x[
        (x["_ny"].dt.date == day)
        & (x["_ny"].dt.time >= datetime.strptime("09:30", "%H:%M").time())
        & (x["_ny"].dt.time <= datetime.strptime("16:00", "%H:%M").time())
    ]


def _projected_regular_volume(regular: pd.DataFrame, actual_volume: float) -> float:
    if regular.empty:
        return actual_volume
    latest = regular["_ny"].iloc[-1]
    market_open = latest.replace(hour=9, minute=30, second=0, microsecond=0)
    elapsed = max(1.0, min(390.0, (latest - market_open).total_seconds() / 60.0 + 1.0))
    if elapsed >= 385:
        return actual_volume
    return actual_volume * (390.0 / elapsed)


def _tiingo_latest_overnight(ticker: str, secrets: dict) -> tuple[float | None, datetime | None, str]:
    token = str(secrets.get("tiingo_token", "")).strip()
    if not token:
        return None, None, "Tiingo BOATS not configured"

    url = f"https://api.tiingo.com/boats/{ticker}"
    headers = {
        "Authorization": f"Token {token}",
        "Content-Type": "application/json",
    }

    try:
        r = requests.get(url, headers=headers, timeout=12)
        if r.status_code != 200:
            return None, None, f"Tiingo BOATS HTTP {r.status_code}"

        payload = r.json()
        if isinstance(payload, list):
            item = payload[0] if payload else {}
        elif isinstance(payload, dict):
            item = payload
        else:
            item = {}

        # Tiingo's tngoLast may use last or a reasonable midpoint proxy.
        price = item.get("tngoLast")
        if price is None:
            price = item.get("last")
        if price is None:
            price = item.get("mid")

        ts = (
            item.get("lastSaleTimestamp")
            or item.get("quoteTimestamp")
            or item.get("timestamp")
        )

        if price is None or not ts:
            return None, None, "Tiingo BOATS returned no current overnight price"

        when = pd.Timestamp(ts).to_pydatetime()
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)

        return float(price), when.astimezone(NY), "Tiingo BOATS"
    except Exception as exc:
        return None, None, f"Tiingo BOATS unavailable ({type(exc).__name__})"


def _quote_age_minutes(ts: datetime | None) -> float:
    if ts is None:
        return 99999.0
    now = datetime.now(NY)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=NY)
    return max(0.0, (now - ts.astimezone(NY)).total_seconds() / 60.0)


def _completed_regular_daily(daily: pd.DataFrame, now: datetime, session: str) -> pd.DataFrame:
    out = daily.dropna(subset=["Open", "High", "Low", "Close"]).copy().sort_index()
    if out.empty:
        return out
    dates = pd.Index(pd.to_datetime(out.index).date)
    # During the regular session yfinance may include an unfinished current-day daily bar.
    if session == "REGULAR" and dates[-1] == now.date():
        out = out.iloc[:-1]
    return out


def _live_close_frame(base: pd.DataFrame, live_price: float, now: datetime, session: str) -> pd.DataFrame:
    """Create a mark-to-market daily frame for close-based indicators only."""
    out = base.copy()
    if out.empty:
        return out

    last_date = pd.to_datetime(out.index[-1]).date()
    if session in ("POST-MARKET", "REGULAR") and last_date == now.date():
        out.iloc[-1, out.columns.get_loc("Close")] = live_price
        out.iloc[-1, out.columns.get_loc("High")] = max(float(out["High"].iloc[-1]), live_price)
        out.iloc[-1, out.columns.get_loc("Low")] = min(float(out["Low"].iloc[-1]), live_price)
    elif session in ("PRE-MARKET", "OVERNIGHT") or (session == "REGULAR" and last_date != now.date()):
        last_close = float(out["Close"].iloc[-1])
        new_idx = pd.Timestamp(now.date())
        if new_idx in out.index:
            new_idx = out.index[-1] + pd.Timedelta(days=1)
        out.loc[new_idx, ["Open", "High", "Low", "Close", "Volume"]] = [
            last_close,
            max(last_close, live_price),
            min(last_close, live_price),
            live_price,
            0.0,
        ]
        out = out.sort_index()
    return out


def _status(score: float) -> str:
    if score >= 9.5:
        return "STRONG SETUP"
    if score >= 7.5:
        return "SETUP READY"
    if score >= 6.0:
        return "WATCH"
    if score >= 4.0:
        return "WEAK"
    return "AVOID"


def analyze_ticker(ticker: str, config: dict | None = None, secrets: dict | None = None) -> SwingResult:
    ticker = ticker.upper().strip()
    config = config or {}
    secrets = secrets if secrets is not None else load_secrets()
    now = datetime.now(NY)
    session = market_session(now)
    stale_after = float(config.get("stale_after_minutes", 10))

    daily_raw = _download(ticker, "18mo", "1d")
    if daily_raw.empty or len(daily_raw) < 220:
        raise RuntimeError(f"Not enough daily price history returned for {ticker}.")

    try:
        intra = _download(ticker, "7d", "1m", prepost=True)
    except Exception:
        intra = pd.DataFrame()

    base = _completed_regular_daily(daily_raw, now, session)
    if len(base) < 210:
        base = daily_raw.dropna(subset=["Open", "High", "Low", "Close"]).copy()

    regular_close = float(base["Close"].iloc[-1])
    live_price = regular_close
    quote_ts = pd.Timestamp(base.index[-1]).to_pydatetime()
    if quote_ts.tzinfo is None:
        quote_ts = quote_ts.replace(tzinfo=NY)
    source = "Yahoo daily close"

    y_price, y_ts = _latest_yahoo_bar(intra)

    if session == "OVERNIGHT":
        t_price, t_ts, t_source = _tiingo_latest_overnight(ticker, secrets)
        if t_price is not None:
            live_price, quote_ts, source = t_price, t_ts, t_source
        elif y_price is not None and y_ts is not None:
            live_price, quote_ts, source = y_price, y_ts, "Yahoo extended fallback"
        else:
            source = t_source
    elif session in ("PRE-MARKET", "REGULAR", "POST-MARKET"):
        if y_price is not None and y_ts is not None:
            live_price, quote_ts, source = y_price, y_ts, "Yahoo 1m extended"
    else:
        if y_price is not None and y_ts is not None and _quote_age_minutes(y_ts) < 120:
            live_price, quote_ts, source = y_price, y_ts, "Yahoo last extended"

    # Optional caller-supplied current-price override. This is used by interactive
    # tabs when the user explicitly chooses a manual/current price source.
    override_price = 0.0
    try:
        override_price = float(config.get("current_price_override", 0) or 0)
    except Exception:
        override_price = 0.0
    if override_price > 0:
        live_price = override_price
        quote_ts = now
        source = str(config.get("current_price_source_override") or "Manual/current-price override")
        live_available = True
        quote_age = 0.0
    else:
        quote_age = _quote_age_minutes(quote_ts)
        live_available = session == "MARKET CLOSED" or quote_age <= stale_after

    # If regular trading is open, replace/append the current day's regular bar for ATR/ADX/volume.
    base_live = base.copy()
    regular = _regular_intraday(intra, now.date())
    projected_volume = float(base_live["Volume"].iloc[-1])
    volume_basis = "Last completed regular session"

    if not regular.empty and session in ("REGULAR", "POST-MARKET"):
        bar = {
            "Open": float(regular["Open"].iloc[0]),
            "High": float(regular["High"].max()),
            "Low": float(regular["Low"].min()),
            "Close": float(regular["Close"].iloc[-1]),
            "Volume": float(regular["Volume"].sum()),
        }
        dates = pd.Index(pd.to_datetime(base_live.index).date)
        if now.date() in dates:
            pos = list(dates).index(now.date())
            idx_label = base_live.index[pos]
            for k, v in bar.items():
                base_live.loc[idx_label, k] = v
        else:
            base_live.loc[pd.Timestamp(now.date()), list(bar.keys())] = list(bar.values())
            base_live = base_live.sort_index()

        projected_volume = (
            _projected_regular_volume(regular, bar["Volume"])
            if session == "REGULAR"
            else bar["Volume"]
        )
        volume_basis = "Projected current regular session" if session == "REGULAR" else "Completed current regular session"

    # Extended-hours score is a mark-to-market version of daily close-based indicators.
    live_df = _live_close_frame(base_live, live_price, now, session).tail(340).copy()
    close = live_df["Close"].astype(float)

    live_df["EMA20"] = close.ewm(span=20, adjust=False).mean()
    live_df["EMA50"] = close.ewm(span=50, adjust=False).mean()
    live_df["EMA200"] = close.ewm(span=200, adjust=False).mean()
    live_df["RSI2"] = _rsi(close, 2)
    live_df["RSI14"] = _rsi(close, 14)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    live_df["MACD"] = ema12 - ema26
    live_df["MACD_SIGNAL"] = live_df["MACD"].ewm(span=9, adjust=False).mean()
    live_df["MACD_HIST"] = live_df["MACD"] - live_df["MACD_SIGNAL"]

    strength_df = base_live.tail(340).copy()
    strength_df["ATR14"] = _atr(strength_df, 14)
    adx, plus_di, minus_di = _adx(strength_df, 14)
    strength_df["ADX14"] = adx
    strength_df["PLUS_DI"] = plus_di
    strength_df["MINUS_DI"] = minus_di

    # Regular-session volume context only. Extended volume is intentionally not mixed
    # with full-day RVOL because it can greatly exaggerate thin overnight activity.
    regular_volume = strength_df["Volume"].astype(float)
    avg_vol20 = float(regular_volume.iloc[-21:-1].mean()) if len(regular_volume) >= 21 else float(regular_volume.mean())
    if session not in ("REGULAR", "POST-MARKET"):
        projected_volume = float(regular_volume.iloc[-1])
    rvol = float(projected_volume / avg_vol20) if avg_vol20 > 0 else 0.0

    last = live_df.iloc[-1]
    prev = live_df.iloc[-2]
    slast = strength_df.iloc[-1]

    # Prior 20 regular sessions determine structure. During post-market, exclude
    # today's just-completed regular bar so a new same-day high can still trigger
    # a breakout alert against the level that existed before today's session.
    structure_source = base
    if (
        session == "POST-MARKET"
        and len(base) > 20
        and pd.to_datetime(base.index[-1]).date() == now.date()
    ):
        structure_source = base.iloc[:-1]
    structure = structure_source.tail(20)
    support20 = float(structure["Low"].min())
    resistance20 = float(structure["High"].max())

    atr = float(slast["ATR14"])
    stop = support20 - 0.25 * atr
    risk = max(0.01, live_price - stop)
    reward = max(0.0, resistance20 - live_price)
    rr = reward / risk if risk > 0 else 0.0

    short = 0.0
    short += 0.75 if live_price > last["EMA20"] else 0
    short += 0.75 if last["EMA20"] > last["EMA50"] else 0
    short += 0.50 if last["EMA20"] > live_df["EMA20"].iloc[-6] else 0

    intermediate = 0.0
    intermediate += 0.50 if live_price > last["EMA50"] else 0
    intermediate += 0.50 if last["EMA50"] > last["EMA200"] else 0
    intermediate += 0.50 if live_price > last["EMA200"] else 0
    intermediate += 0.50 if last["EMA50"] > live_df["EMA50"].iloc[-11] else 0

    momentum = 0.0
    rsi14 = float(last["RSI14"])
    rsi2 = float(last["RSI2"])
    if 45 <= rsi14 <= 68:
        momentum += 0.75
    elif 40 <= rsi14 <= 75:
        momentum += 0.50
    elif 35 <= rsi14 <= 80:
        momentum += 0.25
    momentum += 0.50 if last["MACD"] > last["MACD_SIGNAL"] else 0
    momentum += 0.50 if last["MACD_HIST"] > live_df["MACD_HIST"].iloc[-4] else 0
    if 5 <= rsi2 <= 35:
        momentum += 0.25
    elif 35 < rsi2 <= 70:
        momentum += 0.15

    strength = 0.0
    adx14 = float(slast["ADX14"])
    if adx14 >= 25:
        strength += 1.00
    elif adx14 >= 20:
        strength += 0.75
    elif adx14 >= 15:
        strength += 0.25
    strength += 0.75 if slast["PLUS_DI"] > slast["MINUS_DI"] else 0
    if len(strength_df) >= 4:
        strength += 0.25 if slast["ADX14"] > strength_df["ADX14"].iloc[-4] else 0

    volume_score = 0.0
    if rvol >= 1.5:
        volume_score += 1.00
    elif rvol >= 1.1:
        volume_score += 0.75
    elif rvol >= 0.8:
        volume_score += 0.50
    elif rvol >= 0.6:
        volume_score += 0.25

    # Directional volume gets full credit only during/after the regular session.
    if session in ("REGULAR", "POST-MARKET"):
        regular_prev_close = float(strength_df["Close"].iloc[-2]) if len(strength_df) >= 2 else float(strength_df["Close"].iloc[-1])
        volume_score += 0.50 if float(strength_df["Close"].iloc[-1]) > regular_prev_close and rvol >= 1.0 else 0
        obv_dir = np.sign(strength_df["Close"].diff()).fillna(0)
        obv = (obv_dir * regular_volume).fillna(0).cumsum()
        volume_score += 0.50 if len(obv) >= 6 and obv.iloc[-1] > obv.iloc[-6] else 0
    else:
        # Outside regular hours, retain a maximum of 1 point from volume context.
        volume_score = min(1.0, volume_score)

    entry = 0.0
    ema20 = float(last["EMA20"])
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

    # Reference price for the displayed session move.
    if session == "REGULAR":
        if len(base) >= 2 and pd.to_datetime(base.index[-1]).date() == now.date():
            reference_close = float(base["Close"].iloc[-2])
        else:
            reference_close = regular_close
    elif session == "POST-MARKET" and not regular.empty:
        reference_close = float(regular["Close"].iloc[-1])
    else:
        reference_close = regular_close
    change_pct = ((live_price / reference_close) - 1.0) * 100 if reference_close else 0.0

    if session == "OVERNIGHT" and "Tiingo BOATS" not in source:
        data_note = (
            "Overnight scoring is running, but true 8 PM–4 AM ET prices require a Tiingo "
            "BOATS entitlement and API token. Without it the app falls back to Yahoo when "
            "available and marks stale data."
        )
    else:
        data_note = (
            "Close-based indicators are marked to the latest session price. "
            "ATR/ADX/support/resistance and volume context remain anchored to regular-session data."
        )

    return SwingResult(
        ticker=ticker,
        timestamp=now.isoformat(timespec="seconds"),
        quote_timestamp=quote_ts.astimezone(NY).isoformat(timespec="seconds") if quote_ts else "",
        price=round(float(live_price), 4),
        regular_close=round(float(reference_close), 4),
        session_change_pct=round(float(change_pct), 2),
        score=score,
        status=_status(score),
        market_session=session,
        data_source=source,
        live_available=bool(live_available),
        quote_age_minutes=round(float(quote_age), 1),
        rsi2=round(rsi2, 2),
        rsi14=round(rsi14, 2),
        macd=round(float(last["MACD"]), 4),
        macd_signal=round(float(last["MACD_SIGNAL"]), 4),
        macd_hist=round(float(last["MACD_HIST"]), 4),
        adx14=round(adx14, 2),
        plus_di=round(float(slast["PLUS_DI"]), 2),
        minus_di=round(float(slast["MINUS_DI"]), 2),
        atr14=round(atr, 4),
        atr_pct=round((atr / live_price) * 100, 2),
        ema20=round(ema20, 4),
        ema50=round(float(last["EMA50"]), 4),
        ema200=round(float(last["EMA200"]), 4),
        avg_volume20=round(avg_vol20, 0),
        current_volume=round(float(projected_volume), 0),
        projected_rvol=round(rvol, 2),
        volume_basis=volume_basis,
        support20=round(support20, 4),
        resistance20=round(resistance20, 4),
        reward_risk=round(rr, 2),
        short_trend=round(short, 2),
        intermediate_trend=round(intermediate, 2),
        momentum=round(momentum, 2),
        strength=round(strength, 2),
        volume_score=round(volume_score, 2),
        entry_location=round(entry, 2),
        data_note=data_note,
    )
