from __future__ import annotations

"""Inverse/mirrored candlestick chart helpers.

The inverse chart is a geometric vertical mirror of the selected OHLC window.
It does not reverse time and it does not use reciprocal pricing.  Prices are
reflected around a pivot so candle bodies/wicks keep the exact same distance,
while up/down direction (and therefore conventional green/red coloring) flips.
"""

from datetime import datetime
from typing import Any

import pandas as pd

import market_data as yf
from market_data import normalize_symbol, data_route

NY = "America/New_York"

SUPPORTED_TIMEFRAMES = ["1m", "2m", "3m", "5m", "10m", "15m", "30m", "1h", "4h", "1d", "1w"]

# Fetch from the finest practical native interval and locally resample only
# where the requested interval is not consistently supported by Yahoo.
_TF_FETCH = {
    "1m": ("1m", None),
    "2m": ("2m", None),
    "3m": ("1m", "3min"),
    "5m": ("5m", None),
    "10m": ("5m", "10min"),
    "15m": ("15m", None),
    "30m": ("30m", None),
    "1h": ("60m", None),
    "4h": ("60m", "4h"),
    "1d": ("1d", None),
    "1w": ("1d", "W-FRI"),
}

_RECENT_WINDOWS = {
    "1m": ["1d", "2d", "5d", "7d"],
    "2m": ["1d", "5d", "1mo", "2mo"],
    "3m": ["1d", "2d", "5d", "7d"],
    "5m": ["1d", "5d", "1mo", "2mo"],
    "10m": ["1d", "5d", "1mo", "2mo"],
    "15m": ["1d", "5d", "1mo", "2mo"],
    "30m": ["1d", "5d", "1mo", "2mo"],
    "1h": ["5d", "1mo", "3mo", "6mo", "1y", "2y"],
    "4h": ["5d", "1mo", "3mo", "6mo", "1y", "2y"],
    "1d": ["1mo", "3mo", "6mo", "1y", "2y", "5y"],
    "1w": ["6mo", "1y", "2y", "5y", "10y"],
}


def recent_windows(timeframe: str) -> list[str]:
    return list(_RECENT_WINDOWS.get(str(timeframe), ["5d", "1mo"]))


def _flatten_ohlcv(frame: pd.DataFrame) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    x = frame.copy()
    attrs = dict(getattr(frame, "attrs", {}) or {})
    if isinstance(x.columns, pd.MultiIndex):
        # yfinance commonly returns (Price, Ticker), but tolerate the inverse.
        level0 = {str(v) for v in x.columns.get_level_values(0)}
        level1 = {str(v) for v in x.columns.get_level_values(1)}
        wanted = {"Open", "High", "Low", "Close", "Volume"}
        if wanted & level0:
            x.columns = x.columns.get_level_values(0)
        elif wanted & level1:
            x.columns = x.columns.get_level_values(1)
        else:
            x.columns = [str(c[0]) for c in x.columns]
    rename = {str(c).strip().lower(): c for c in x.columns}
    selected: dict[str, pd.Series] = {}
    for canonical in ["Open", "High", "Low", "Close", "Volume"]:
        key = canonical.lower()
        if key in rename:
            selected[canonical] = pd.to_numeric(x[rename[key]], errors="coerce")
    if not all(k in selected for k in ("Open", "High", "Low", "Close")):
        return pd.DataFrame(columns=["Open", "High", "Low", "Close", "Volume"])
    out = pd.DataFrame(selected, index=x.index)
    if "Volume" not in out:
        out["Volume"] = 0.0
    out = out.replace([float("inf"), float("-inf")], pd.NA).dropna(subset=["Open", "High", "Low", "Close"])
    out = out[~out.index.duplicated(keep="last")].sort_index()
    try:
        idx = pd.DatetimeIndex(out.index)
        if idx.tz is None:
            idx = idx.tz_localize("UTC")
        idx = idx.tz_convert(NY)
        out.index = idx
    except Exception:
        pass
    out.attrs.update(attrs)
    return out


def _resample_ohlcv(frame: pd.DataFrame, rule: str | None) -> pd.DataFrame:
    if not rule or frame.empty:
        return frame
    attrs = dict(frame.attrs)
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    out = frame.resample(rule, label="left", closed="left").agg(agg)
    out = out.dropna(subset=["Open", "High", "Low", "Close"])
    out.attrs.update(attrs)
    return out


def _coerce_range_timestamp(value: Any) -> pd.Timestamp | None:
    if value is None or value == "":
        return None
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        ts = ts.tz_localize(NY)
    else:
        ts = ts.tz_convert(NY)
    return ts


def load_chart_frame(
    ticker: str,
    timeframe: str,
    *,
    period: str | None = None,
    start: Any = None,
    end: Any = None,
    include_extended: bool = True,
) -> pd.DataFrame:
    """Load one normalized OHLCV frame using Swing Score Pro's central router."""
    symbol = normalize_symbol(ticker)
    tf = str(timeframe or "5m")
    if tf not in SUPPORTED_TIMEFRAMES:
        raise ValueError(f"Unsupported timeframe: {tf}")
    base_interval, rule = _TF_FETCH[tf]
    kwargs: dict[str, Any] = {
        "interval": base_interval,
        "progress": False,
        "auto_adjust": False,
        "prepost": bool(include_extended),
        "threads": False,
    }
    start_ts = _coerce_range_timestamp(start)
    end_ts = _coerce_range_timestamp(end)
    if start_ts is not None or end_ts is not None:
        if start_ts is None or end_ts is None:
            raise ValueError("Both start and end are required for a custom range.")
        if end_ts <= start_ts:
            raise ValueError("End time must be after start time.")
        kwargs["start"] = start_ts.to_pydatetime()
        # Yahoo treats end as exclusive. Add a tiny amount so a selected final
        # minute/hour isn't accidentally excluded; harmless for Dukascopy.
        kwargs["end"] = (end_ts + pd.Timedelta(seconds=1)).to_pydatetime()
    else:
        kwargs["period"] = str(period or recent_windows(tf)[0])

    raw = yf.download(symbol, **kwargs)
    out = _flatten_ohlcv(raw)
    if out.empty:
        return out
    out = _resample_ohlcv(out, rule)
    out.attrs.update({
        "ticker": symbol,
        "timeframe": tf,
        "base_interval": base_interval,
        "resample_rule": rule,
        "data_route": data_route(symbol),
    })
    return out


def mirror_ohlc(frame: pd.DataFrame, pivot: float | None = None) -> tuple[pd.DataFrame, float]:
    """Reflect OHLC vertically around `pivot`, swapping high/low correctly."""
    if frame is None or frame.empty:
        return pd.DataFrame(), float("nan")
    x = _flatten_ohlcv(frame)
    if x.empty:
        return pd.DataFrame(), float("nan")
    if pivot is None:
        pivot = (float(x["High"].max()) + float(x["Low"].min())) / 2.0
    pivot = float(pivot)
    inv = pd.DataFrame(index=x.index)
    inv["Open"] = 2.0 * pivot - x["Open"]
    inv["High"] = 2.0 * pivot - x["Low"]
    inv["Low"] = 2.0 * pivot - x["High"]
    inv["Close"] = 2.0 * pivot - x["Close"]
    inv["Volume"] = x.get("Volume", 0.0)
    inv.attrs.update(dict(x.attrs))
    inv.attrs.update({"inverse": True, "mirror_pivot": pivot})
    return inv, pivot


def chart_payload(frame: pd.DataFrame, pivot: float | None = None, max_rows: int | None = None) -> dict[str, Any]:
    """JSON-friendly original + inverse rows for the standalone mobile API."""
    x = _flatten_ohlcv(frame)
    if max_rows and len(x) > int(max_rows):
        x = x.tail(int(max_rows))
    inv, pivot_value = mirror_ohlc(x, pivot=pivot)

    def rows(df: pd.DataFrame) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for ts, row in df.iterrows():
            out.append({
                "time": pd.Timestamp(ts).isoformat(),
                "open": float(row["Open"]),
                "high": float(row["High"]),
                "low": float(row["Low"]),
                "close": float(row["Close"]),
                "volume": float(row.get("Volume", 0.0) or 0.0),
            })
        return out

    return {
        "ticker": str(x.attrs.get("ticker") or ""),
        "timeframe": str(x.attrs.get("timeframe") or ""),
        "pivot": float(pivot_value),
        "rows": rows(x),
        "inverse_rows": rows(inv),
        "route": x.attrs.get("data_route") or {},
        "count": int(len(x)),
        "start": pd.Timestamp(x.index[0]).isoformat() if len(x) else None,
        "end": pd.Timestamp(x.index[-1]).isoformat() if len(x) else None,
    }
