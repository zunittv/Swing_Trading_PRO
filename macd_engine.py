
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import hashlib
import json
import math
import time
import uuid
import threading

import numpy as np
import pandas as pd
import market_data as yf

from notifier import send_ntfy
from scanner_engine import discover_candidates

NY = ZoneInfo("America/New_York")
BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
CACHE_DIR = DATA / "macd_cache"
ALERT_STATE = DATA / "macd_alert_state.json"
ALERT_STATUS = DATA / "macd_alert_status.json"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

TIMEFRAMES = ["1m", "15m", "30m", "1h", "4h", "1D", "1W"]

TF_SPECS = {
    "1m":  {"period": "7d",  "interval": "1m",  "prepost": True},
    "15m": {"period": "1mo", "interval": "15m", "prepost": True},
    "30m": {"period": "1mo", "interval": "30m", "prepost": True},
    "1h":  {"period": None, "interval": "1h", "prepost": True},
    "4h":  {"period": None, "interval": "1h", "prepost": True},
    "1D":  {"period": "2y", "interval": "1d", "prepost": False},
    "1W":  {"period": "10y", "interval": "1wk", "prepost": False},
}

DEFAULT_ENABLED = {"30m", "1h", "4h", "1D"}

FRAME_TTL_SECONDS = {
    "1m": 45,
    "15m": 120,
    "30m": 180,
    "1h": 240,
    "4h": 240,
    "1D": 900,
    "1W": 1800,
}
_FRAME_CACHE: dict[tuple[str, str], tuple[float, pd.DataFrame]] = {}
_FRAME_CACHE_LOCK = threading.Lock()


def _default_rule(enabled: bool = False) -> dict:
    return {
        "enabled": enabled,
        "fast": 12,
        "slow": 26,
        "signal": 9,
        "macd_range": [-5.0, 5.0],
        "signal_range": [-5.0, 5.0],
        "hist_range": [-5.0, 5.0],
        "macd_change_range": [-5.0, 5.0],
        "hist_change_range": [-5.0, 5.0],
        "macd_direction": "Any",
        "hist_direction": "Any",
        "zero_state": "Any",
        "cross": "Any",
        "lookback": 3,
        "cross_lookback": 3,
    }


def default_macd_profile() -> dict:
    return {
        "basis": "ATR normalized",
        "slider_abs_max": 5.0,
        "require_mode": "All enabled",
        "minimum_matches": 1,
        "timeframes": {
            tf: _default_rule(tf in DEFAULT_ENABLED)
            for tf in TIMEFRAMES
        },
    }


def _preset_profile(enabled_rules: dict[str, dict], require_mode: str = "All enabled", minimum_matches: int = 1) -> dict:
    profile = default_macd_profile()
    for tf in TIMEFRAMES:
        profile["timeframes"][tf]["enabled"] = False
    for tf, updates in enabled_rules.items():
        if tf not in profile["timeframes"]:
            continue
        profile["timeframes"][tf]["enabled"] = True
        profile["timeframes"][tf].update(updates)
    profile["require_mode"] = require_mode
    profile["minimum_matches"] = minimum_matches
    return normalize_profile(profile)


def suggested_macd_profiles() -> dict[str, dict]:
    """
    Suggested starting points for the MACD Lab. These are research templates,
    not signals. Values use ATR-normalized MACD so they are reasonably portable
    across stocks with different prices.
    """
    wide = [-5.0, 5.0]
    near_zero = [-0.55, 0.55]
    slightly_negative = [-2.25, 0.20]
    positive_zone = [-0.20, 3.00]
    improving = [0.0, 5.0]

    return {
        "Early Bullish Reversal": {
            "description": "Looks for MACD still low/negative on higher timeframes but curling upward, with lower timeframes beginning to confirm.",
            "best_for": "Finding a possible swing entry before full momentum expansion.",
            "profile": _preset_profile({
                "30m": {
                    "macd_range": slightly_negative, "signal_range": wide, "hist_range": near_zero,
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising",
                    "zero_state": "Any", "cross": "Bullish cross", "cross_lookback": 4,
                },
                "1h": {
                    "macd_range": slightly_negative, "signal_range": wide, "hist_range": [-0.75, 0.55],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising",
                    "zero_state": "Any", "cross": "Any",
                },
                "4h": {
                    "macd_range": [-3.0, 0.35], "signal_range": wide, "hist_range": [-1.25, 0.75],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising",
                    "zero_state": "Any", "cross": "Any",
                },
                "1D": {
                    "macd_range": [-3.5, 0.75], "signal_range": wide, "hist_range": [-1.5, 1.0],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising",
                    "zero_state": "Any", "cross": "Any",
                },
            }, "At least N", 3),
        },
        "Bullish Cross Confirmation": {
            "description": "Requires recent bullish MACD crosses on the lower/intermediate timeframes and improving 4H momentum.",
            "best_for": "Entry confirmation after a reversal has started.",
            "profile": _preset_profile({
                "15m": {
                    "macd_range": wide, "signal_range": wide, "hist_range": [-0.35, 1.5],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising",
                    "cross": "Bullish cross", "cross_lookback": 3,
                },
                "30m": {
                    "macd_range": wide, "signal_range": wide, "hist_range": [-0.35, 1.5],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising",
                    "cross": "Bullish cross", "cross_lookback": 3,
                },
                "1h": {
                    "macd_range": wide, "signal_range": wide, "hist_range": [-0.45, 1.5],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising",
                    "cross": "Above signal",
                },
                "4h": {
                    "macd_range": wide, "signal_range": wide, "hist_range": [-0.75, 2.0],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising",
                    "cross": "Any",
                },
            }, "At least N", 3),
        },
        "Pullback Reset": {
            "description": "Looks for short-term MACD cooling near/below zero while 4H/Daily momentum remains constructive.",
            "best_for": "Buying a controlled pullback inside a larger bullish trend.",
            "profile": _preset_profile({
                "15m": {
                    "macd_range": [-1.5, 0.35], "signal_range": wide, "hist_range": [-0.65, 0.35],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising", "cross": "Any",
                },
                "30m": {
                    "macd_range": [-1.75, 0.45], "signal_range": wide, "hist_range": [-0.75, 0.45],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising", "cross": "Any",
                },
                "1h": {
                    "macd_range": [-2.0, 0.75], "signal_range": wide, "hist_range": [-0.85, 0.65],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising", "cross": "Any",
                },
                "4h": {
                    "macd_range": [-1.0, 3.0], "signal_range": wide, "hist_range": [-0.65, 2.0],
                    "macd_change_range": wide, "hist_change_range": improving,
                    "macd_direction": "Any", "hist_direction": "Rising", "cross": "Any",
                },
                "1D": {
                    "macd_range": positive_zone, "signal_range": wide, "hist_range": [-1.0, 3.0],
                    "macd_change_range": wide, "hist_change_range": wide,
                    "macd_direction": "Any", "hist_direction": "Any", "zero_state": "Above zero", "cross": "Any",
                },
            }, "At least N", 4),
        },
        "Momentum Continuation": {
            "description": "Requires positive MACD structure and signal-line confirmation across 30m, 1H and 4H.",
            "best_for": "Continuation entries after momentum is already established.",
            "profile": _preset_profile({
                "30m": {
                    "macd_range": positive_zone, "signal_range": wide, "hist_range": [0.0, 3.0],
                    "macd_change_range": [-0.25, 5.0], "hist_change_range": [-0.35, 5.0],
                    "macd_direction": "Rising", "hist_direction": "Any",
                    "zero_state": "Above zero", "cross": "Above signal",
                },
                "1h": {
                    "macd_range": positive_zone, "signal_range": wide, "hist_range": [0.0, 3.0],
                    "macd_change_range": [-0.25, 5.0], "hist_change_range": [-0.35, 5.0],
                    "macd_direction": "Rising", "hist_direction": "Any",
                    "zero_state": "Above zero", "cross": "Above signal",
                },
                "4h": {
                    "macd_range": positive_zone, "signal_range": wide, "hist_range": [-0.15, 3.0],
                    "macd_change_range": [-0.35, 5.0], "hist_change_range": [-0.5, 5.0],
                    "macd_direction": "Any", "hist_direction": "Any",
                    "zero_state": "Above zero", "cross": "Above signal",
                },
                "1D": {
                    "macd_range": [-0.25, 4.0], "signal_range": wide, "hist_range": [-0.75, 3.0],
                    "macd_change_range": wide, "hist_change_range": wide,
                    "macd_direction": "Any", "hist_direction": "Any",
                    "zero_state": "Any", "cross": "Any",
                },
            }, "At least N", 3),
        },
        "Deep Oversold Turn": {
            "description": "Looks for deeply negative MACD values that have stopped worsening and are beginning to turn upward.",
            "best_for": "Higher-risk early reversal research after a sharp selloff.",
            "profile": _preset_profile({
                "30m": {
                    "macd_range": [-5.0, -0.35], "signal_range": wide, "hist_range": [-1.5, 0.5],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising", "cross": "Any",
                },
                "1h": {
                    "macd_range": [-5.0, -0.35], "signal_range": wide, "hist_range": [-1.75, 0.6],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising", "cross": "Any",
                },
                "4h": {
                    "macd_range": [-5.0, -0.15], "signal_range": wide, "hist_range": [-2.0, 0.8],
                    "macd_change_range": improving, "hist_change_range": improving,
                    "macd_direction": "Rising", "hist_direction": "Rising", "cross": "Any",
                },
            }, "At least N", 2),
        },
        "Bearish Momentum Warning": {
            "description": "Looks for weakening/crossing-down MACD across short and intermediate timeframes.",
            "best_for": "Exit-risk or short-bias monitoring rather than long entry.",
            "profile": _preset_profile({
                "15m": {
                    "macd_range": wide, "signal_range": wide, "hist_range": [-3.0, 0.35],
                    "macd_change_range": [-5.0, 0.0], "hist_change_range": [-5.0, 0.0],
                    "macd_direction": "Falling", "hist_direction": "Falling",
                    "cross": "Bearish cross", "cross_lookback": 3,
                },
                "30m": {
                    "macd_range": wide, "signal_range": wide, "hist_range": [-3.0, 0.35],
                    "macd_change_range": [-5.0, 0.0], "hist_change_range": [-5.0, 0.0],
                    "macd_direction": "Falling", "hist_direction": "Falling",
                    "cross": "Below signal",
                },
                "1h": {
                    "macd_range": wide, "signal_range": wide, "hist_range": [-3.0, 0.45],
                    "macd_change_range": [-5.0, 0.0], "hist_change_range": [-5.0, 0.0],
                    "macd_direction": "Falling", "hist_direction": "Falling",
                    "cross": "Below signal",
                },
                "4h": {
                    "macd_range": wide, "signal_range": wide, "hist_range": [-3.0, 0.75],
                    "macd_change_range": [-5.0, 0.2], "hist_change_range": [-5.0, 0.2],
                    "macd_direction": "Falling", "hist_direction": "Falling",
                    "cross": "Any",
                },
            }, "At least N", 3),
        },
    }


def normalize_profile(profile: dict | None) -> dict:
    base = default_macd_profile()
    if not isinstance(profile, dict):
        return base

    out = deepcopy(base)
    out["basis"] = str(profile.get("basis", base["basis"]))
    out["slider_abs_max"] = float(profile.get("slider_abs_max", base["slider_abs_max"]))
    out["require_mode"] = str(profile.get("require_mode", base["require_mode"]))
    out["minimum_matches"] = int(profile.get("minimum_matches", base["minimum_matches"]))

    incoming = profile.get("timeframes", {})
    for tf in TIMEFRAMES:
        rule = incoming.get(tf, {}) if isinstance(incoming, dict) else {}
        out["timeframes"][tf].update(rule if isinstance(rule, dict) else {})

        r = out["timeframes"][tf]
        r["enabled"] = bool(r.get("enabled", False))
        r["fast"] = max(2, min(50, int(r.get("fast", 12))))
        r["slow"] = max(r["fast"] + 1, min(100, int(r.get("slow", 26))))
        r["signal"] = max(2, min(50, int(r.get("signal", 9))))
        r["lookback"] = max(1, min(20, int(r.get("lookback", 3))))
        r["cross_lookback"] = max(1, min(20, int(r.get("cross_lookback", 3))))

        for key in ("macd_range", "signal_range", "hist_range", "macd_change_range", "hist_change_range"):
            value = r.get(key, [-5.0, 5.0])
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                value = [-5.0, 5.0]
            lo, hi = float(value[0]), float(value[1])
            if lo > hi:
                lo, hi = hi, lo
            r[key] = [lo, hi]

    enabled_count = sum(1 for r in out["timeframes"].values() if r.get("enabled"))
    out["minimum_matches"] = max(1, min(max(1, enabled_count), out["minimum_matches"]))
    return out


def _safe(v, default=0.0) -> float:
    try:
        x = float(v)
        return x if np.isfinite(x) else default
    except Exception:
        return default


def _flat(df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        level0 = set(map(str, out.columns.get_level_values(0)))
        level1 = set(map(str, out.columns.get_level_values(1))) if out.columns.nlevels > 1 else set()
        try:
            if ticker in level0:
                out = out[ticker]
            elif ticker in level1:
                out = out.xs(ticker, axis=1, level=1, drop_level=True)
        except Exception:
            return pd.DataFrame()
    out.columns = [str(c).title() for c in out.columns]
    needed = {"Open", "High", "Low", "Close", "Volume"}
    if not needed.issubset(out.columns):
        return pd.DataFrame()
    return out[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])


def _hourly_window():
    end = datetime.now(NY)
    return end - timedelta(days=58), end


def _download_frame(ticker: str, tf: str, force: bool = False) -> pd.DataFrame:
    ticker = ticker.upper().strip()
    cache_key = (ticker, tf)
    ttl = FRAME_TTL_SECONDS.get(tf, 60)

    if not force:
        with _FRAME_CACHE_LOCK:
            cached = _FRAME_CACHE.get(cache_key)
        if cached and (time.time() - cached[0]) <= ttl:
            return cached[1].copy()

    spec = TF_SPECS[tf]
    if tf in ("1h", "4h"):
        start, end = _hourly_window()
        try:
            df = yf.download(
                ticker,
                start=start,
                end=end,
                interval="1h",
                auto_adjust=True,
                progress=False,
                threads=False,
                prepost=True,
            )
        except Exception:
            df = pd.DataFrame()

        if df is None or df.empty:
            try:
                df = yf.download(
                    ticker,
                    period="1mo",
                    interval="1h",
                    auto_adjust=True,
                    progress=False,
                    threads=False,
                    prepost=True,
                )
            except Exception:
                df = pd.DataFrame()

        frame = _flat(df, ticker)
        result = _resample_4h(frame) if tf == "4h" else frame
        with _FRAME_CACHE_LOCK:
            _FRAME_CACHE[cache_key] = (time.time(), result.copy())
        return result

    df = yf.download(
        ticker,
        period=spec["period"],
        interval=spec["interval"],
        auto_adjust=True,
        progress=False,
        threads=False,
        prepost=spec["prepost"],
    )
    result = _flat(df, ticker)
    with _FRAME_CACHE_LOCK:
        _FRAME_CACHE[cache_key] = (time.time(), result.copy())
    return result


def _resample_4h(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    x = df.copy()
    idx = pd.DatetimeIndex(x.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    x.index = idx.tz_convert(NY)
    return (
        x.resample("4h", origin="start_day", offset="4h")
        .agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"})
        .dropna(subset=["Open", "High", "Low", "Close"])
    )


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


def _basis_series(series: pd.Series, close: pd.Series, atr: pd.Series, basis: str) -> pd.Series:
    basis = str(basis)
    if basis == "Raw":
        return series.astype(float)
    if basis == "% of price":
        denom = close.replace(0, np.nan)
        return (series / denom * 100.0).replace([np.inf, -np.inf], np.nan)
    # default: ATR normalized
    denom = atr.replace(0, np.nan)
    return (series / denom).replace([np.inf, -np.inf], np.nan)


def _cross_info(hist: pd.Series, lookback: int) -> tuple[str, int | None]:
    h = hist.dropna().astype(float)
    if len(h) < 2:
        return "NONE", None

    latest = h.iloc[-1]
    previous = h.iloc[-2]
    if previous <= 0 < latest:
        return "BULLISH CROSS", 0
    if previous >= 0 > latest:
        return "BEARISH CROSS", 0

    max_back = min(lookback, len(h) - 1)
    for bars_ago in range(1, max_back + 1):
        a = h.iloc[-1 - bars_ago]
        b = h.iloc[-bars_ago]
        if a <= 0 < b:
            return "BULLISH CROSS", bars_ago
        if a >= 0 > b:
            return "BEARISH CROSS", bars_ago
    return "NONE", None


def calculate_macd_snapshot(frame: pd.DataFrame, tf: str, rule: dict, basis: str) -> dict:
    if frame is None or frame.empty:
        raise RuntimeError("no price history")

    fast = int(rule.get("fast", 12))
    slow = int(rule.get("slow", 26))
    signal_len = int(rule.get("signal", 9))
    lookback = int(rule.get("lookback", 3))
    cross_lookback = int(rule.get("cross_lookback", 3))

    min_bars = slow + signal_len + max(lookback, cross_lookback) + 3
    x = frame.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    if len(x) < min_bars:
        raise RuntimeError(f"{tf}: only {len(x)} bars; need ~{min_bars} for custom MACD")

    close = x["Close"].astype(float)
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    macd = ema_fast - ema_slow
    signal = macd.ewm(span=signal_len, adjust=False).mean()
    hist = macd - signal
    atr = _atr(x, 14)

    macd_b = _basis_series(macd, close, atr, basis)
    signal_b = _basis_series(signal, close, atr, basis)
    hist_b = _basis_series(hist, close, atr, basis)

    line_now = _safe(macd_b.iloc[-1])
    signal_now = _safe(signal_b.iloc[-1])
    hist_now = _safe(hist_b.iloc[-1])
    line_prev = _safe(macd_b.iloc[-1 - lookback])
    hist_prev = _safe(hist_b.iloc[-1 - lookback])

    cross_type, cross_bars_ago = _cross_info(hist_b, cross_lookback)

    try:
        timestamp = pd.Timestamp(x.index[-1]).isoformat()
    except Exception:
        timestamp = str(x.index[-1])

    return {
        "timeframe": tf,
        "timestamp": timestamp,
        "bars": int(len(x)),
        "fast": fast,
        "slow": slow,
        "signal_length": signal_len,
        "basis": basis,
        "price": round(_safe(close.iloc[-1]), 6),
        "atr": round(_safe(atr.iloc[-1]), 6),
        "macd": round(line_now, 6),
        "signal": round(signal_now, 6),
        "hist": round(hist_now, 6),
        "macd_change": round(line_now - line_prev, 6),
        "hist_change": round(hist_now - hist_prev, 6),
        "macd_direction": "RISING" if line_now > line_prev else "FALLING" if line_now < line_prev else "FLAT",
        "hist_direction": "RISING" if hist_now > hist_prev else "FALLING" if hist_now < hist_prev else "FLAT",
        "cross": cross_type,
        "cross_bars_ago": cross_bars_ago,
        "above_signal": bool(hist_now > 0),
        "above_zero": bool(line_now > 0),
        "lookback": lookback,
    }


def _range_fit(value: float, rng: list[float] | tuple[float, float]) -> tuple[bool, float]:
    lo, hi = float(rng[0]), float(rng[1])
    if lo <= value <= hi:
        return True, 100.0
    width = max(abs(hi - lo), max(abs(lo), abs(hi)) * 0.25, 0.1)
    distance = lo - value if value < lo else value - hi
    fit = max(0.0, 100.0 * (1.0 - distance / (width * 2.0)))
    return False, fit


def evaluate_rule(snapshot: dict, rule: dict) -> dict:
    checks: list[dict] = []

    for key, label, snap_key in (
        ("macd_range", "MACD range", "macd"),
        ("signal_range", "Signal range", "signal"),
        ("hist_range", "Histogram range", "hist"),
        ("macd_change_range", "MACD change range", "macd_change"),
        ("hist_change_range", "Histogram change range", "hist_change"),
    ):
        passed, fit = _range_fit(float(snapshot[snap_key]), rule.get(key, [-5, 5]))
        checks.append({"name": label, "passed": passed, "fit": fit})

    wanted = str(rule.get("macd_direction", "Any"))
    if wanted != "Any":
        passed = snapshot["macd_direction"] == wanted.upper()
        checks.append({"name": f"MACD {wanted}", "passed": passed, "fit": 100.0 if passed else 0.0})

    wanted = str(rule.get("hist_direction", "Any"))
    if wanted != "Any":
        passed = snapshot["hist_direction"] == wanted.upper()
        checks.append({"name": f"Hist {wanted}", "passed": passed, "fit": 100.0 if passed else 0.0})

    zero = str(rule.get("zero_state", "Any"))
    if zero == "Above zero":
        passed = bool(snapshot["above_zero"])
        checks.append({"name": "MACD above zero", "passed": passed, "fit": 100.0 if passed else 0.0})
    elif zero == "Below zero":
        passed = not bool(snapshot["above_zero"])
        checks.append({"name": "MACD below zero", "passed": passed, "fit": 100.0 if passed else 0.0})

    cross = str(rule.get("cross", "Any"))
    if cross == "Above signal":
        passed = bool(snapshot["above_signal"])
        checks.append({"name": "MACD above signal", "passed": passed, "fit": 100.0 if passed else 0.0})
    elif cross == "Below signal":
        passed = not bool(snapshot["above_signal"])
        checks.append({"name": "MACD below signal", "passed": passed, "fit": 100.0 if passed else 0.0})
    elif cross == "Bullish cross":
        passed = snapshot["cross"] == "BULLISH CROSS"
        checks.append({"name": "Bullish cross", "passed": passed, "fit": 100.0 if passed else 0.0})
    elif cross == "Bearish cross":
        passed = snapshot["cross"] == "BEARISH CROSS"
        checks.append({"name": "Bearish cross", "passed": passed, "fit": 100.0 if passed else 0.0})

    matched = all(c["passed"] for c in checks) if checks else True
    fit = float(np.mean([c["fit"] for c in checks])) if checks else 100.0

    misses = [c["name"] for c in checks if not c["passed"]]
    return {
        "matched": matched,
        "fit_pct": round(fit, 1),
        "checks": checks,
        "misses": misses,
    }



def _as_ny_timestamp(value) -> pd.Timestamp:
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        ts = ts.tz_localize(NY)
    else:
        ts = ts.tz_convert(NY)
    return ts


def _historical_window(tf: str, target: pd.Timestamp) -> tuple[datetime, datetime]:
    target = _as_ny_timestamp(target)
    if tf == "1m":
        before, after = timedelta(days=6), timedelta(hours=6)
    elif tf in ("15m", "30m"):
        before, after = timedelta(days=45), timedelta(days=2)
    elif tf in ("1h", "4h"):
        before, after = timedelta(days=58), timedelta(days=2)
    elif tf == "1D":
        before, after = timedelta(days=730), timedelta(days=5)
    else:
        before, after = timedelta(days=1460), timedelta(days=14)
    return (target - before).to_pydatetime(), (target + after).to_pydatetime()


def _download_historical_frame(ticker: str, tf: str, target) -> pd.DataFrame:
    ticker = ticker.upper().strip()
    target_ts = _as_ny_timestamp(target)
    start, end = _historical_window(tf, target_ts)
    interval = TF_SPECS[tf]["interval"]
    source_interval = "1h" if tf == "4h" else interval
    prepost = tf not in ("1D", "1W")

    try:
        df = yf.download(
            ticker,
            start=start,
            end=end,
            interval=source_interval,
            auto_adjust=True,
            progress=False,
            threads=False,
            prepost=prepost,
        )
    except Exception as exc:
        raise RuntimeError(f"historical Yahoo request failed: {type(exc).__name__}: {exc}")

    frame = _flat(df, ticker)
    if frame.empty:
        raise RuntimeError(
            f"Yahoo returned no {tf} history around {target_ts.strftime('%Y-%m-%d %H:%M %Z')}. "
            "Older intraday replay can be unavailable because Yahoo limits intraday history."
        )
    if tf == "4h":
        frame = _resample_4h(frame)
    return frame


def _completed_history(frame: pd.DataFrame, tf: str, target) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    x = frame.copy()
    idx = pd.DatetimeIndex(x.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    idx = idx.tz_convert(NY)
    x.index = idx
    target_ts = _as_ny_timestamp(target)

    if tf == "1D":
        if target_ts.hour >= 16:
            mask = x.index.date <= target_ts.date()
        else:
            mask = x.index.date < target_ts.date()
        return x.loc[mask]

    if tf == "1W":
        monday = (target_ts - pd.Timedelta(days=target_ts.weekday())).normalize()
        friday_close = monday + pd.Timedelta(days=4, hours=16)
        if target_ts >= friday_close:
            return x.loc[x.index <= monday]
        return x.loc[x.index < monday]

    minutes = {"1m": 1, "15m": 15, "30m": 30, "1h": 60, "4h": 240}[tf]
    cutoff = target_ts - pd.Timedelta(minutes=minutes)
    return x.loc[x.index <= cutoff]


def _macd_chart_rows(frame: pd.DataFrame, rule: dict, basis: str, bars: int = 90) -> list[dict]:
    if frame is None or frame.empty:
        return []
    x = frame.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    if x.empty:
        return []

    fast = int(rule.get("fast", 12))
    slow = int(rule.get("slow", 26))
    signal_len = int(rule.get("signal", 9))
    close = x["Close"].astype(float)
    ema_fast = close.ewm(span=fast, adjust=False).mean()
    ema_slow = close.ewm(span=slow, adjust=False).mean()
    macd = ema_fast - ema_slow
    signal = macd.ewm(span=signal_len, adjust=False).mean()
    hist = macd - signal
    atr = _atr(x, 14)

    macd_b = _basis_series(macd, close, atr, basis)
    signal_b = _basis_series(signal, close, atr, basis)
    hist_b = _basis_series(hist, close, atr, basis)

    out = pd.DataFrame({
        "Price": close,
        "MACD": macd_b,
        "Signal": signal_b,
        "Histogram": hist_b,
    }).replace([np.inf, -np.inf], np.nan).dropna().tail(max(20, min(250, int(bars))))

    rows = []
    for idx, row in out.iterrows():
        try:
            stamp = pd.Timestamp(idx).isoformat()
        except Exception:
            stamp = str(idx)
        rows.append({
            "timestamp": stamp,
            "price": round(_safe(row["Price"]), 6),
            "macd": round(_safe(row["MACD"]), 6),
            "signal": round(_safe(row["Signal"]), 6),
            "hist": round(_safe(row["Histogram"]), 6),
        })
    return rows


def analyze_macd_at_time(
    ticker: str,
    target,
    profile: dict | None,
    timeframes: list[str] | None = None,
    chart_bars: int = 90,
) -> dict:
    """
    Historical MACD replay using completed bars only as of the selected ET time.
    Intraday availability is subject to Yahoo's historical-data limits.
    """
    ticker = ticker.upper().strip()
    profile = normalize_profile(profile)
    target_ts = _as_ny_timestamp(target)

    requested = [
        tf for tf in (timeframes or TIMEFRAMES)
        if tf in TIMEFRAMES
    ]
    if not requested:
        requested = [tf for tf in TIMEFRAMES if profile["timeframes"][tf].get("enabled")]
    if not requested:
        requested = ["1h", "4h", "1D"]

    rows = []
    errors = []
    basis = profile.get("basis", "ATR normalized")

    for tf in requested:
        rule = profile["timeframes"][tf]
        try:
            raw = _download_historical_frame(ticker, tf, target_ts)
            completed = _completed_history(raw, tf, target_ts)
            if completed.empty:
                raise RuntimeError("no completed bars existed by the selected timestamp")
            snapshot = calculate_macd_snapshot(completed, tf, rule, basis)
            evaluation = evaluate_rule(snapshot, rule)
            chart = _macd_chart_rows(completed, rule, basis, chart_bars)
            rows.append({
                **snapshot,
                **evaluation,
                "chart": chart,
                "requested_timestamp": target_ts.isoformat(),
            })
        except Exception as exc:
            msg = f"{tf}: {type(exc).__name__}: {exc}"
            errors.append(msg)
            rows.append({
                "timeframe": tf,
                "available": False,
                "matched": False,
                "fit_pct": 0.0,
                "error": str(exc),
                "chart": [],
            })

    valid = [r for r in rows if not r.get("error")]
    return {
        "ticker": ticker,
        "requested_timestamp": target_ts.isoformat(),
        "basis": basis,
        "timeframes": rows,
        "available_count": len(valid),
        "requested_count": len(requested),
        "errors": errors,
        "profile_hash": _profile_hash(profile),
        "generated_at": datetime.now(NY).isoformat(timespec="seconds"),
        "note": (
            "Replay uses completed bars only as of the selected timestamp. "
            "Yahoo can refuse older intraday history; Daily/Weekly replay has a much longer usable history."
        ),
    }



def profile_from_historical_replay(
    replay_result: dict,
    base_profile: dict | None = None,
    tolerance_pct: float = 15.0,
    minimum_width: float | None = None,
    require_mode: str = "All enabled",
) -> dict:
    """
    Turn a historical replay snapshot into an editable MACD Lab profile.

    Each replayed timeframe becomes enabled. Numeric slider ranges are centered
    on the historical MACD / signal / histogram / delta readings with a user
    controlled tolerance. Direction, zero-line state and signal relationship
    are copied from the historical bar so the resulting profile can be edited,
    saved, scanned market-wide or tested on specific tickers.
    """
    replay_result = replay_result or {}
    base = normalize_profile(base_profile or default_macd_profile())
    out = deepcopy(base)
    basis = str(replay_result.get("basis") or base.get("basis") or "ATR normalized")
    out["basis"] = basis

    tol = max(0.0, min(200.0, float(tolerance_pct)))
    if minimum_width is None:
        minimum_width = 0.08 if basis == "ATR normalized" else 0.03 if basis == "% of price" else 0.01
    min_width = max(0.000001, float(minimum_width))

    # A historical capture should initially mean "match all captured TFs".
    for tf in TIMEFRAMES:
        out["timeframes"][tf]["enabled"] = False

    valid_count = 0
    max_abs = 0.0

    def centered(value: float) -> list[float]:
        nonlocal max_abs
        v = _safe(value)
        half = max(abs(v) * tol / 100.0, min_width)
        lo, hi = v - half, v + half
        max_abs = max(max_abs, abs(lo), abs(hi))
        return [round(lo, 6), round(hi, 6)]

    for row in replay_result.get("timeframes", []):
        if not isinstance(row, dict) or row.get("error"):
            continue
        tf = str(row.get("timeframe", ""))
        if tf not in out["timeframes"]:
            continue

        rule = out["timeframes"][tf]
        rule["enabled"] = True
        valid_count += 1

        # Preserve the MACD lengths/lookbacks used during replay.
        rule["fast"] = int(row.get("fast", rule.get("fast", 12)))
        rule["slow"] = int(row.get("slow", rule.get("slow", 26)))
        rule["signal"] = int(row.get("signal_length", rule.get("signal", 9)))
        rule["lookback"] = int(row.get("lookback", rule.get("lookback", 3)))
        if row.get("cross_bars_ago") is not None:
            rule["cross_lookback"] = max(
                int(rule.get("cross_lookback", 3)),
                int(row.get("cross_bars_ago", 0)) + 1,
            )

        rule["macd_range"] = centered(float(row.get("macd", 0)))
        rule["signal_range"] = centered(float(row.get("signal", 0)))
        rule["hist_range"] = centered(float(row.get("hist", 0)))
        rule["macd_change_range"] = centered(float(row.get("macd_change", 0)))
        rule["hist_change_range"] = centered(float(row.get("hist_change", 0)))

        md = str(row.get("macd_direction", "")).upper()
        hd = str(row.get("hist_direction", "")).upper()
        rule["macd_direction"] = "Rising" if md == "RISING" else "Falling" if md == "FALLING" else "Any"
        rule["hist_direction"] = "Rising" if hd == "RISING" else "Falling" if hd == "FALLING" else "Any"

        rule["zero_state"] = "Above zero" if bool(row.get("above_zero")) else "Below zero"

        cross = str(row.get("cross", "")).upper()
        if cross == "BULLISH CROSS":
            rule["cross"] = "Bullish cross"
        elif cross == "BEARISH CROSS":
            rule["cross"] = "Bearish cross"
        else:
            rule["cross"] = "Above signal" if bool(row.get("above_signal")) else "Below signal"

    if valid_count <= 0:
        raise RuntimeError("Historical replay has no usable timeframe snapshots to capture.")

    out["require_mode"] = require_mode if require_mode in ("All enabled", "At least N") else "All enabled"
    out["minimum_matches"] = valid_count if out["require_mode"] == "All enabled" else max(1, valid_count - 1)

    # Ensure the UI sliders can visibly contain every captured range.
    current_scale = float(out.get("slider_abs_max", 5.0) or 5.0)
    out["slider_abs_max"] = round(max(current_scale, max_abs * 1.15, 0.25), 3)

    return normalize_profile(out)


def _profile_hash(profile: dict) -> str:
    payload = json.dumps(normalize_profile(profile), sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _cache_path(ticker: str, profile: dict) -> Path:
    return CACHE_DIR / f"{ticker.replace('^','_')}_{_profile_hash(profile)}.json"


def _fresh(path: Path, seconds: int) -> bool:
    return path.exists() and (time.time() - path.stat().st_mtime) <= max(0, seconds)


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2), encoding="utf-8")
    tmp.replace(path)


def analyze_macd_ticker(
    ticker: str,
    profile: dict | None,
    cache_seconds: int = 0,
    force: bool = False,
) -> dict:
    ticker = ticker.upper().strip()
    profile = normalize_profile(profile)
    path = _cache_path(ticker, profile)

    if not force and cache_seconds > 0 and _fresh(path, cache_seconds):
        cached = _load_json(path, {})
        if cached:
            return cached

    enabled = [
        tf for tf in TIMEFRAMES
        if profile["timeframes"][tf].get("enabled")
    ]
    if not enabled:
        return {
            "ticker": ticker,
            "available": False,
            "reason": "No MACD timeframes are enabled in the profile.",
            "timeframes": [],
        }

    rows = []
    errors = []
    basis = profile.get("basis", "ATR normalized")

    # Share one 1H download between 1H and 4H to reduce Yahoo requests.
    shared_hourly = None
    if "1h" in enabled or "4h" in enabled:
        try:
            shared_hourly = _download_frame(ticker, "1h", force=force)
        except Exception as exc:
            errors.append(f"1h data: {type(exc).__name__}: {exc}")
            shared_hourly = pd.DataFrame()

    for tf in enabled:
        rule = profile["timeframes"][tf]
        try:
            if tf == "1h":
                frame = shared_hourly
            elif tf == "4h":
                frame = _resample_4h(shared_hourly)
            else:
                frame = _download_frame(ticker, tf, force=force)

            snapshot = calculate_macd_snapshot(frame, tf, rule, basis)
            evaluation = evaluate_rule(snapshot, rule)
            rows.append({
                **snapshot,
                **evaluation,
            })
        except Exception as exc:
            errors.append(f"{tf}: {type(exc).__name__}: {exc}")
            rows.append({
                "timeframe": tf,
                "available": False,
                "matched": False,
                "fit_pct": 0.0,
                "error": str(exc),
            })

    valid = [r for r in rows if "error" not in r and r.get("available", True)]
    matched_count = sum(1 for r in valid if r.get("matched"))
    enabled_count = len(enabled)

    mode = profile.get("require_mode", "All enabled")
    if mode == "At least N":
        required = max(1, min(enabled_count, int(profile.get("minimum_matches", 1))))
    else:
        required = enabled_count

    overall_match = matched_count >= required and len(valid) >= required
    fit_pct = float(np.mean([r.get("fit_pct", 0.0) for r in rows])) if rows else 0.0

    out = {
        "ticker": ticker,
        "timestamp": datetime.now(NY).isoformat(timespec="seconds"),
        "available": bool(valid),
        "basis": basis,
        "enabled_timeframes": enabled,
        "required_matches": required,
        "matched_count": matched_count,
        "overall_match": overall_match,
        "fit_pct": round(fit_pct, 1),
        "timeframes": rows,
        "errors": errors,
        "profile_hash": _profile_hash(profile),
    }
    _save_json(path, out)
    return out


def scan_macd_market(config: dict) -> dict:
    profile = normalize_profile(config.get("macd_scanner_profile"))
    target = max(1, min(10, int(config.get("macd_scanner_target_count", 5))))
    limit = max(target, min(60, int(config.get("macd_scanner_candidate_limit", 25))))
    workers = max(1, min(6, int(config.get("macd_scanner_workers", 3))))
    cache_seconds = max(0, int(config.get("macd_scanner_cache_seconds", 60)))

    discovery_cfg = dict(config)
    # A MACD pattern may occur on a red/flat day, so do not require positive
    # same-day momentum just to enter the custom MACD universe.
    discovery_cfg["scanner_min_change_pct"] = min(float(discovery_cfg.get("scanner_min_change_pct", 0.25)), -5.0)
    discovery_cfg["scanner_fallback_candidate_limit"] = max(
        int(discovery_cfg.get("scanner_fallback_candidate_limit", 90)),
        limit * 2,
    )

    candidates, notes = discover_candidates(discovery_cfg)
    candidates = candidates[:limit]

    analyzed = []
    if candidates:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(
                    analyze_macd_ticker,
                    c["symbol"],
                    profile,
                    cache_seconds,
                    False,
                ): c
                for c in candidates
            }
            for future in as_completed(futures):
                meta = futures[future]
                try:
                    result = future.result()
                except Exception as exc:
                    result = {
                        "ticker": meta["symbol"],
                        "available": False,
                        "overall_match": False,
                        "fit_pct": 0.0,
                        "errors": [f"{type(exc).__name__}: {exc}"],
                        "timeframes": [],
                    }
                result["name"] = meta.get("name", meta["symbol"])
                result["price"] = meta.get("price", 0.0)
                result["day_change_pct"] = meta.get("change", 0.0)
                analyzed.append(result)

    analyzed.sort(
        key=lambda x: (
            0 if x.get("overall_match") else 1,
            -float(x.get("fit_pct", 0.0)),
        )
    )

    top = analyzed[:target]
    for i, item in enumerate(top, 1):
        item["rank"] = i
        item["match_label"] = "EXACT MACD MATCH" if item.get("overall_match") else "CLOSEST MACD MATCH"

    exact_count = sum(1 for x in analyzed if x.get("overall_match"))
    notes.append(
        f"Custom MACD scan: {exact_count} exact match(es) from {len(analyzed)} analyzed candidates. "
        f"If fewer than {target} exact matches exist, closest matches are shown by fit %."
    )

    return {
        "timestamp": datetime.now(NY).isoformat(timespec="seconds"),
        "market": config.get("scanner_market", "US"),
        "candidate_count": len(candidates),
        "analyzed_count": len(analyzed),
        "exact_match_count": exact_count,
        "top5": top,
        "profile": profile,
        "notes": notes,
    }


def new_alert_rule(
    ticker: str,
    name: str,
    profile: dict,
    cooldown_minutes: int = 60,
    profile_name: str | None = None,
) -> dict:
    return {
        "id": uuid.uuid4().hex[:10],
        "name": name.strip() or f"{ticker.upper()} MACD pattern",
        "ticker": ticker.upper().strip(),
        "profile_name": (profile_name or "").strip(),
        "enabled": True,
        "cooldown_minutes": max(5, int(cooldown_minutes)),
        "profile": normalize_profile(profile),
        "created_at": datetime.now(NY).isoformat(timespec="seconds"),
    }


def _alert_message(alert: dict, result: dict) -> str:
    lines = [
        f"{alert.get('ticker')} matched {alert.get('name', 'MACD pattern')}",
        (
            f"Profile: {alert.get('profile_name')}"
            if alert.get("profile_name") else "Profile: custom"
        ),
        f"Basis: {result.get('basis')} | Fit {float(result.get('fit_pct', 0)):.1f}%",
        f"Matched {result.get('matched_count', 0)}/{len(result.get('enabled_timeframes', []))} enabled timeframes",
    ]

    for row in result.get("timeframes", []):
        if row.get("error"):
            lines.append(f"{row.get('timeframe')}: unavailable")
            continue
        lines.append(
            f"{row.get('timeframe')}: MACD {float(row.get('macd', 0)):+.3f} | "
            f"Sig {float(row.get('signal', 0)):+.3f} | Hist {float(row.get('hist', 0)):+.3f} | "
            f"{row.get('macd_direction')} / {row.get('hist_direction')} | {row.get('cross')}"
        )
    return "\n".join(lines)


def check_macd_alerts(config: dict) -> dict:
    alerts = [
        a for a in config.get("macd_alerts", [])
        if isinstance(a, dict) and a.get("enabled", True) and str(a.get("ticker", "")).strip()
    ]
    state = _load_json(ALERT_STATE, {})
    statuses = {}
    cache_seconds = max(0, int(config.get("macd_alert_cache_seconds", 45)))
    now = datetime.now(NY)

    for alert in alerts:
        alert_id = str(alert.get("id") or uuid.uuid4().hex[:10])
        ticker = str(alert.get("ticker", "")).upper().strip()
        profile = normalize_profile(alert.get("profile"))
        old = state.get(alert_id, {})

        try:
            result = analyze_macd_ticker(ticker, profile, cache_seconds=cache_seconds)
            matched = bool(result.get("overall_match"))
        except Exception as exc:
            result = {
                "ticker": ticker,
                "available": False,
                "overall_match": False,
                "errors": [f"{type(exc).__name__}: {exc}"],
                "timeframes": [],
            }
            matched = False

        previous_matched = bool(old.get("matched", False))
        last_alert_raw = old.get("last_alert")
        last_alert = None
        if last_alert_raw:
            try:
                last_alert = datetime.fromisoformat(last_alert_raw)
                if last_alert.tzinfo is None:
                    last_alert = last_alert.replace(tzinfo=NY)
            except Exception:
                last_alert = None

        cooldown = timedelta(minutes=max(5, int(alert.get("cooldown_minutes", 60))))
        cooled = last_alert is None or (now - last_alert) >= cooldown

        notified = False
        notify_error = None
        if matched and not previous_matched and cooled:
            ok, msg = send_ntfy(
                config.get("ntfy_server", "https://ntfy.sh"),
                str(config.get("ntfy_topic", "")),
                f"{ticker} MACD entry pattern",
                _alert_message(alert, result),
                4,
                "chart_with_upwards_trend",
            )
            notified = bool(ok)
            if not ok:
                notify_error = msg
            if ok:
                last_alert_raw = now.isoformat(timespec="seconds")

        # Re-arm automatically after the pattern stops matching.
        state[alert_id] = {
            "matched": matched,
            "last_alert": last_alert_raw,
            "last_checked": now.isoformat(timespec="seconds"),
            "ticker": ticker,
        }

        statuses[alert_id] = {
            "id": alert_id,
            "name": alert.get("name"),
            "ticker": ticker,
            "matched": matched,
            "notified": notified,
            "notify_error": notify_error,
            "last_alert": last_alert_raw,
            "last_checked": now.isoformat(timespec="seconds"),
            "fit_pct": result.get("fit_pct"),
            "matched_count": result.get("matched_count"),
            "required_matches": result.get("required_matches"),
            "basis": result.get("basis"),
            "timeframes": result.get("timeframes", []),
            "errors": result.get("errors", []),
        }

    # Remove old state for deleted alerts.
    active_ids = {str(a.get("id")) for a in alerts}
    state = {k: v for k, v in state.items() if k in active_ids}
    _save_json(ALERT_STATE, state)
    _save_json(ALERT_STATUS, {
        "timestamp": now.isoformat(timespec="seconds"),
        "alerts": statuses,
    })
    return statuses
