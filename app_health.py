from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

import market_data as yf
from market_data import data_route, normalize_symbol


def _flatten_columns(frame: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    out = frame.copy()
    if isinstance(out.columns, pd.MultiIndex):
        sym = normalize_symbol(symbol)
        levels = [set(map(str, out.columns.get_level_values(i))) for i in range(out.columns.nlevels)]
        try:
            if sym in levels[0]:
                out = out[sym]
            elif sym in levels[-1]:
                out = out.xs(sym, level=-1, axis=1)
            elif out.columns.nlevels == 2:
                out.columns = out.columns.get_level_values(0)
        except Exception:
            try:
                out.columns = out.columns.get_level_values(0)
            except Exception:
                pass
    return out


def _interval_period(interval: str) -> str:
    i = str(interval or "5m").lower()
    if i in ("1m", "2m", "3m", "5m", "10m", "15m", "30m", "60m", "1h"):
        return "5d"
    if i in ("4h",):
        return "1mo"
    return "6mo"


def run_symbol_health(symbol: str, interval: str = "5m", prepost: bool = True) -> dict[str, Any]:
    sym = normalize_symbol(symbol)
    route = data_route(sym)
    out: dict[str, Any] = {
        "symbol": sym, "interval": interval, "route": route, "ok": False, "rows": 0,
        "last_bar": None, "age_minutes": None, "ohlc_valid": False, "volume_present": False,
        "source": route.get("provider"), "warnings": [], "error": None,
    }
    try:
        frame = yf.download(sym, period=_interval_period(interval), interval=interval, prepost=bool(prepost), progress=False, auto_adjust=False)
        frame = _flatten_columns(frame, sym)
        if frame is None or frame.empty:
            out["warnings"].append("Provider returned no rows for this symbol/timeframe.")
            return out
        out["rows"] = int(len(frame))
        needed = [c for c in ("Open", "High", "Low", "Close") if c in frame.columns]
        out["ohlc_valid"] = len(needed) == 4 and not frame[needed].tail(min(50, len(frame))).isna().all(axis=None)
        out["volume_present"] = "Volume" in frame.columns and pd.to_numeric(frame["Volume"], errors="coerce").fillna(0).abs().sum() > 0
        try:
            ts = pd.Timestamp(frame.index[-1])
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            else:
                ts = ts.tz_convert("UTC")
            out["last_bar"] = ts.isoformat()
            out["age_minutes"] = round(max(0.0, (pd.Timestamp.now(tz="UTC") - ts).total_seconds() / 60.0), 1)
        except Exception:
            pass
        attrs = getattr(frame, "attrs", {}) or {}
        out["source"] = attrs.get("data_source") or attrs.get("provider") or out["source"]
        out["ok"] = bool(out["rows"] > 0 and out["ohlc_valid"])
        if not out["volume_present"]:
            out["warnings"].append("No usable volume was present in the returned sample; volume-based tools may be limited.")
        return out
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out


def local_system_health(base: Path) -> list[dict[str, Any]]:
    data = base / "data"
    checks = []
    checks.append({"item": "data folder", "status": "OK" if data.exists() else "Missing", "detail": "Temporary market cache"})
    checks.append({"item": "Personal settings", "status": "Device", "detail": "Use Tools → Backup & restore to export your data."})
    duka = data / "dukascopy_cache" / "XAUUSD"
    checks.append({"item": "XAUUSD cache", "status": "Ready" if duka.exists() else "Empty", "detail": "Populated when public history is available"})
    return checks
