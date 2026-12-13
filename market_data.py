from __future__ import annotations

"""Central market-data router with first-class free XAUUSD support.

V56 free XAU/USD routing:
- PRIMARY historical/live source: Dukascopy public datafeed (no API key/login).
  * M1: daily BID_candles_min_1.bi5
  * H1: monthly BID_candles_hour_1.bi5
  * D1: yearly BID_candles_day_1.bi5
  * current ticks: hourly HHh_ticks.bi5
- FREE fallback: Twelve Data XAU/USD trial/demo route when Dukascopy is unavailable.
- XAUUSD NEVER falls through to Yahoo and NEVER substitutes GC=F.
- All ordinary equities continue through the real yfinance module unchanged.

The module deliberately behaves like a small yfinance-compatible facade so the
rest of Swing Score Pro can keep using yf.download / yf.Ticker.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
import calendar
import json
import lzma
import math
import os
import re
import struct
import time
from typing import Any, Iterable

import pandas as pd
import requests

try:
    from premium_market_data import oanda_configured, oanda_xau_latest, oanda_xau_candles
except Exception:
    def oanda_configured(*args, **kwargs): return False
    def oanda_xau_latest(*args, **kwargs): return {"available": False}
    def oanda_xau_candles(*args, **kwargs): return pd.DataFrame()
try:
    import yfinance as _yf
except Exception:  # Keep free XAUUSD usable even before/without Yahoo dependencies.
    _yf = None

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
SECRETS = DATA / "secrets.json"
DUKA_CACHE = DATA / "dukascopy_cache" / "XAUUSD"
DATA.mkdir(exist_ok=True)
DUKA_CACHE.mkdir(parents=True, exist_ok=True)

# Keep spot-gold aliases explicit.  Plain GOLD is a real Yahoo equity ticker
# (Barrick Mining) and must never be hijacked by the XAUUSD router.
_SPOT_GOLD_ALIASES = {"XAUUSD", "XAU/USD", "XAU-USD", "GOLDUSD", "GOLD/USD"}
_YAHOO_GOLD_FUTURES = {"GC=F"}
_DUKA_ROOT = "https://datafeed.dukascopy.com/datafeed"
_DUKA_SYMBOL = "XAUUSD"
_DUKA_PRICE_DIVISOR = 1000.0
_TWELVE_SYMBOL = "XAU/USD"
_TIINGO_FX_SYMBOL = "xauusd"  # compatibility only; V56 does not require it for gold
_CRYPTO_QUOTES = ("USDT", "USDC", "USD", "BTC", "ETH", "EUR", "CAD", "GBP", "AUD", "JPY")

_FRAME_CACHE: dict[str, tuple[float, pd.DataFrame]] = {}
_PRICE_CACHE: dict[str, tuple[float, dict]] = {}
_MISS_CACHE: dict[str, float] = {}
_CACHE_LOCK = RLock()

_BAR_STRUCT = struct.Struct(">IIIIIf")  # seconds, open, close, low, high, volume
_TICK_STRUCT = struct.Struct(">IIIff")  # ms, ask, bid, askVol, bidVol


def _crypto_parts(symbol: Any) -> tuple[str, str] | None:
    raw = str(symbol or "").strip().upper().replace(" ", "")
    if raw in _SPOT_GOLD_ALIASES or raw in _YAHOO_GOLD_FUTURES:
        return None
    if raw.startswith("X:"):
        raw = raw[2:]
    if "/" in raw:
        raw = raw.replace("/", "-")
    if "-" in raw:
        base, quote = raw.rsplit("-", 1)
        if base and quote in _CRYPTO_QUOTES and base.isalnum():
            return base, quote
    # Also accept common provider-style pairs such as BTCUSD/DASHUSD when the
    # base is at least 2 chars. Avoid guessing arbitrary equity symbols.
    for quote in _CRYPTO_QUOTES:
        if raw.endswith(quote) and len(raw) > len(quote) + 1:
            base = raw[:-len(quote)]
            if base.isalnum() and base in {"BTC","ETH","SOL","DOGE","XRP","ADA","AVAX","LINK","LTC","BCH","DOT","MATIC","SHIB","DASH","XLM","TRX","UNI","ETC","ATOM","XMR","AAVE","FIL","NEAR","ALGO","ICP","HBAR","SUI","TON","PEPE"}:
                return base, quote
    return None


def is_crypto_symbol(symbol: Any) -> bool:
    return _crypto_parts(symbol) is not None


def tiingo_crypto_symbol(symbol: Any) -> str:
    parts = _crypto_parts(symbol)
    return "" if not parts else (parts[0] + parts[1]).lower()


def normalize_symbol(symbol: Any) -> str:
    raw = str(symbol or "").strip().upper().replace(" ", "")
    if raw in _SPOT_GOLD_ALIASES:
        return "XAUUSD"
    parts = _crypto_parts(raw)
    if parts:
        return f"{parts[0]}-{parts[1]}"
    return raw


def is_spot_gold(symbol: Any) -> bool:
    return normalize_symbol(symbol) == "XAUUSD"


def is_yahoo_gold_futures(symbol: Any) -> bool:
    """True only for Yahoo's COMEX gold-futures symbol; never for XAUUSD spot."""
    return normalize_symbol(symbol) in _YAHOO_GOLD_FUTURES


def data_route(symbol: Any) -> dict:
    """Describe the provider route used everywhere in Swing Score Pro.

    XAUUSD is a real spot-metal route and never aliases to GC=F.  GC=F and all
    other Yahoo symbols remain untouched and are sent to yfinance.
    """
    sym = normalize_symbol(symbol)
    if is_spot_gold(sym):
        _premium = bool(oanda_configured())
        return {
            "symbol": "XAUUSD",
            "provider": "OANDA v20" if _premium else "Dukascopy",
            "provider_symbol": "XAU_USD" if _premium else _DUKA_SYMBOL,
            "fallback_provider": "Tiingo FX → Dukascopy → Twelve Data" if _premium else ("Tiingo FX → Dukascopy → Twelve Data" if tiingo_configured() else "Dukascopy → Twelve Data"),
            "fallback_symbol": _DUKA_SYMBOL if _premium else _TWELVE_SYMBOL,
            "yahoo_used": False, "asset_type": "SPOT_METAL",
        }
    if is_crypto_symbol(sym):
        return {
            "symbol": sym, "provider": "Tiingo Crypto" if tiingo_configured() else "Yahoo Finance / yfinance",
            "provider_symbol": tiingo_crypto_symbol(sym) if tiingo_configured() else sym,
            "fallback_provider": "Yahoo Finance / yfinance" if tiingo_configured() else None,
            "fallback_symbol": sym, "yahoo_used": not tiingo_configured(), "asset_type": "CRYPTO",
            "market_hours": "24/7",
        }
    # Databento is primary for covered CME Group futures, including both
    # legacy Yahoo aliases (GC=F) and native continuous symbols (GC.v.0).
    try:
        from subscription_data_router import resolve_future_symbol, configured as _db_ready
        _product, _continuous = resolve_future_symbol(sym)
    except Exception:
        _product, _continuous, _db_ready = None, None, lambda: False
    if _continuous:
        ready = bool(_db_ready())
        return {
            "symbol": sym, "provider": "Databento GLBX.MDP3" if ready else "Databento (key needed)",
            "provider_symbol": _continuous,
            "fallback_provider": "Yahoo Finance / yfinance" if sym.endswith("=F") else "None (direct Databento symbol)",
            "fallback_symbol": sym if sym.endswith("=F") else None,
            "yahoo_used": False, "asset_type": "COMEX_FUTURES" if _product in {"GC", "SI", "HG", "PL", "PA"} else "CME_GROUP_FUTURES",
        }
    return {
        "symbol": sym, "provider": "Yahoo Finance / yfinance", "provider_symbol": sym,
        "fallback_provider": None, "fallback_symbol": None, "yahoo_used": True,
        "asset_type": "YAHOO_SYMBOL",
    }


def provider_symbol(symbol: Any, provider: str = "display") -> str:
    if is_crypto_symbol(symbol):
        return tiingo_crypto_symbol(symbol) if str(provider or "display").lower() in ("tiingo", "crypto") else normalize_symbol(symbol)
    if not is_spot_gold(symbol):
        return str(symbol or "").strip()
    p = str(provider or "display").lower()
    if p in ("dukascopy", "duka", "jforex"):
        return _DUKA_SYMBOL
    if p in ("twelve", "twelvedata", "twelve_data"):
        return _TWELVE_SYMBOL
    if p in ("tiingo", "fx"):
        return _TIINGO_FX_SYMBOL
    return "XAUUSD"


def _load_secrets() -> dict:
    try:
        data = json.loads(SECRETS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _twelve_key(extra: dict | None = None) -> str:
    """Free fallback key resolver; `demo` is enough for the XAU/USD trial route."""
    extra = extra or {}
    saved = _load_secrets()
    key = (
        extra.get("twelve_data_api_key") or extra.get("TWELVE_DATA_API_KEY") or extra.get("twelvedata_api_key")
        or os.getenv("TWELVE_DATA_API_KEY") or os.getenv("TWELVEDATA_API_KEY")
        or saved.get("twelve_data_api_key") or saved.get("TWELVE_DATA_API_KEY") or saved.get("twelvedata_api_key")
        or "demo"
    )
    return str(key).strip() or "demo"


def twelve_data_key(extra: dict | None = None) -> str:
    """Compatibility helper retained for older modules; no key is required by V56 primary gold routing."""
    return _twelve_key(extra)


def _tiingo_key(extra: dict | None = None) -> str:
    extra = extra or {}
    saved = _load_secrets()
    return str(
        extra.get("tiingo_token") or extra.get("TIINGO_API_KEY") or extra.get("TIINGO_API_TOKEN")
        or os.getenv("TIINGO_API_KEY") or os.getenv("TIINGO_API_TOKEN")
        or saved.get("tiingo_token") or saved.get("TIINGO_API_KEY") or saved.get("TIINGO_API_TOKEN") or ""
    ).strip()


def tiingo_configured(extra: dict | None = None) -> bool:
    # Legacy provider functions retained, not selected without a subscription.
    return False


def tiingo_fx_latest(extra: dict | None = None, timeout: int = 6) -> dict:
    """Return Tiingo FX top-of-book for XAUUSD when the account is entitled.

    This is a price/structure fallback only. Spot FX has no centralized traded
    volume, so Volume Pressure should still prefer COMEX GC for confirmation.
    """
    token = _tiingo_key(extra)
    if not token:
        return {"available": False, "reason": "Tiingo token not configured"}
    try:
        r = requests.get(
            f"https://api.tiingo.com/tiingo/fx/{_TIINGO_FX_SYMBOL}/top",
            headers={"Authorization": f"Token {token}"}, timeout=timeout,
        )
        if r.status_code != 200:
            return {"available": False, "reason": f"Tiingo FX HTTP {r.status_code}"}
        payload = r.json()
        row = payload[0] if isinstance(payload, list) and payload else payload if isinstance(payload, dict) else {}
        if not row:
            return {"available": False, "reason": "Tiingo FX returned no quote"}
        bid = float(row.get("bidPrice") or 0)
        ask = float(row.get("askPrice") or 0)
        mid = float(row.get("midPrice") or 0)
        price = mid if mid > 0 else ((bid + ask) / 2.0 if bid > 0 and ask > 0 else max(bid, ask))
        if price <= 0:
            return {"available": False, "reason": "Tiingo FX quote had no usable price"}
        return {
            "available": True, "price": price, "bid": bid or None, "ask": ask or None,
            "bid_volume": row.get("bidSize"), "ask_volume": row.get("askSize"),
            "timestamp": row.get("quoteTimestamp") or datetime.now(timezone.utc).isoformat(),
            "source": "Tiingo FX XAUUSD top-of-book", "provider": "Tiingo FX",
            "yahoo_used": False, "paid_provider_required": False,
        }
    except Exception as exc:
        return {"available": False, "reason": f"Tiingo FX unavailable ({type(exc).__name__})"}


def _tiingo_fx_candles(*, period="1mo", interval="1d", start=None, end=None, extra: dict | None = None, timeout: int = 12) -> pd.DataFrame:
    token = _tiingo_key(extra)
    if not token:
        return pd.DataFrame()
    start_ts, end_ts = _resolve_range(period, start, end)
    raw_interval = str(interval or "1d").strip().lower()
    freq_map = {
        "1m":"1min", "2m":"2min", "3m":"3min", "5m":"5min", "10m":"10min",
        "15m":"15min", "30m":"30min", "60m":"1hour", "1h":"1hour",
        "2h":"2hour", "4h":"4hour", "1d":"1day", "1day":"1day",
    }
    freq = freq_map.get(raw_interval, "1min")
    params = {
        "startDate": start_ts.isoformat(), "endDate": end_ts.isoformat(),
        "resampleFreq": freq,
    }
    try:
        r = requests.get(
            f"https://api.tiingo.com/tiingo/fx/{_TIINGO_FX_SYMBOL}/prices",
            params=params, headers={"Authorization": f"Token {token}"}, timeout=timeout,
        )
        if r.status_code != 200:
            return pd.DataFrame()
        payload = r.json()
        if not isinstance(payload, list) or not payload:
            return pd.DataFrame()
        df = pd.DataFrame(payload)
        if df.empty or "date" not in df.columns:
            return pd.DataFrame()
        idx = pd.to_datetime(df.pop("date"), utc=True, errors="coerce")
        df.index = idx
        ren = {"open":"Open", "high":"High", "low":"Low", "close":"Close", "volume":"Volume"}
        df = df.rename(columns=ren)
        for c in ("Open","High","Low","Close","Volume"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        if "Volume" not in df.columns:
            df["Volume"] = 0.0
        df = df[["Open","High","Low","Close","Volume"]].dropna(subset=["Open","High","Low","Close"]).sort_index()
        if df.empty:
            return df
        df.attrs.update({
            "data_source":"Tiingo FX XAUUSD candles", "display_symbol":"XAUUSD",
            "provider_symbol":_TIINGO_FX_SYMBOL, "yahoo_used":False,
            "futures_proxy_used":False, "paid_provider_required":False,
            "volume_note":"Tiingo FX bars do not provide centralized exchange volume; COMEX GC confirmation remains the preferred volume signal.",
        })
        return df
    except Exception:
        return pd.DataFrame()


def tiingo_crypto_latest(symbol: Any, extra: dict | None = None, timeout: int = 6) -> dict:
    """24/7 crypto last-price route using the existing Tiingo token."""
    token = _tiingo_key(extra)
    pair = tiingo_crypto_symbol(symbol)
    display = normalize_symbol(symbol)
    if not pair:
        return {"available": False, "reason": "Not a recognized crypto pair"}
    if not token:
        return {"available": False, "reason": "Tiingo token not configured"}
    try:
        r = requests.get(
            "https://api.tiingo.com/tiingo/crypto/prices",
            params={"tickers": pair}, headers={"Authorization": f"Token {token}"}, timeout=timeout,
        )
        if r.status_code != 200:
            return {"available": False, "reason": f"Tiingo Crypto HTTP {r.status_code}"}
        payload = r.json()
        rows = payload if isinstance(payload, list) else [payload] if isinstance(payload, dict) else []
        row = next((x for x in rows if str(x.get("ticker", "")).lower() == pair), rows[0] if rows else {})
        pdata = row.get("priceData") or row.get("price_data") or []
        if isinstance(pdata, dict):
            pdata = [pdata]
        last = pdata[-1] if isinstance(pdata, list) and pdata else row
        price = float(last.get("close") or last.get("lastPrice") or last.get("price") or 0)
        if price <= 0:
            return {"available": False, "reason": f"Tiingo Crypto returned no usable {display} price"}
        return {
            "available": True, "symbol": display, "provider_symbol": pair, "price": price,
            "timestamp": last.get("date") or row.get("date") or datetime.now(timezone.utc).isoformat(),
            "volume": last.get("volume"), "volume_notional": last.get("volumeNotional"),
            "trades": last.get("tradesDone"), "source": "Tiingo Crypto consolidated last price",
            "provider": "Tiingo Crypto", "asset_type": "CRYPTO", "market_hours": "24/7",
            "yahoo_used": False,
        }
    except Exception as exc:
        return {"available": False, "reason": f"Tiingo Crypto unavailable ({type(exc).__name__})"}


def _tiingo_crypto_candles(symbol: Any, *, period="1mo", interval="1d", start=None, end=None, extra: dict | None = None, timeout: int = 12) -> pd.DataFrame:
    token = _tiingo_key(extra)
    pair = tiingo_crypto_symbol(symbol)
    display = normalize_symbol(symbol)
    if not token or not pair:
        return pd.DataFrame()
    start_ts, end_ts = _resolve_range(period, start, end)
    raw_interval = str(interval or "1d").lower()
    freq_map = {
        "1m":"1min", "2m":"2min", "3m":"3min", "5m":"5min", "10m":"10min",
        "15m":"15min", "30m":"30min", "60m":"1hour", "1h":"1hour", "2h":"2hour",
        "4h":"4hour", "1d":"1day", "1day":"1day",
    }
    freq = freq_map.get(raw_interval, "1day" if raw_interval in ("1wk","1w","1mo") else "1min")
    params = {"tickers": pair, "startDate": start_ts.isoformat(), "endDate": end_ts.isoformat(), "resampleFreq": freq}
    try:
        r = requests.get("https://api.tiingo.com/tiingo/crypto/prices", params=params, headers={"Authorization": f"Token {token}"}, timeout=timeout)
        if r.status_code != 200:
            return pd.DataFrame()
        payload = r.json()
        rows = payload if isinstance(payload, list) else [payload] if isinstance(payload, dict) else []
        row = next((x for x in rows if str(x.get("ticker", "")).lower() == pair), rows[0] if rows else {})
        pdata = row.get("priceData") or row.get("price_data") or []
        if not isinstance(pdata, list) or not pdata:
            return pd.DataFrame()
        df = pd.DataFrame(pdata)
        if df.empty or "date" not in df.columns:
            return pd.DataFrame()
        idx = pd.to_datetime(df.pop("date"), utc=True, errors="coerce")
        df.index = idx
        df = df.rename(columns={"open":"Open","high":"High","low":"Low","close":"Close","volume":"Volume"})
        for c in ("Open","High","Low","Close","Volume"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        if "Volume" not in df.columns:
            df["Volume"] = 0.0
        df = df[["Open","High","Low","Close","Volume"]].dropna(subset=["Open","High","Low","Close"]).sort_index()
        if raw_interval in ("1wk","1w") and not df.empty:
            df = _resample_ohlcv(df, "1W")
        elif raw_interval == "1mo" and not df.empty:
            df = _resample_ohlcv(df, "30D")
        if not df.empty:
            df.attrs.update({"data_source":"Tiingo Crypto", "display_symbol":display, "provider_symbol":pair,
                             "yahoo_used":False, "asset_type":"CRYPTO", "market_hours":"24/7"})
        return df
    except Exception:
        return pd.DataFrame()


def spot_gold_provider_status(extra: dict | None = None) -> dict:
    oanda = bool(oanda_configured(extra))
    tiingo = bool(tiingo_configured(extra))
    return {
        "symbol": "XAUUSD",
        "historical_provider": "OANDA v20 XAU_USD" if oanda else "Dukascopy public XAUUSD datafeed",
        "historical_auth": "Configured OANDA account/token" if oanda else "No API key / no login required",
        "live_provider": "OANDA v20 pricing" if oanda else ("Tiingo FX top-of-book" if tiingo else "Dukascopy public XAUUSD ticks"),
        "fallback_provider": ("Live: Tiingo FX → Dukascopy → Twelve Data; history: Dukascopy → Tiingo FX → Twelve Data" if oanda else ("Dukascopy → Tiingo FX → Twelve Data" if tiingo else "Twelve Data XAU/USD demo/trial route")),
        "fallback_key": "demo" if _twelve_key(extra) == "demo" else "optional configured key",
        "paid_provider_required": False,
        "premium_provider_active": oanda,
        "tiingo_fx_available": tiingo,
        "yahoo_used": False,
        "futures_proxy_used": False,
        "volume_note": (
            "OANDA candle volume is quote/tick count, not centralized exchange volume. "
            if oanda else
            "Dukascopy bar volume is the sum of best-price tick volumes in Dukascopy's feed; "
            "it is a decentralized spot/CFD liquidity proxy, not centralized exchange volume."
        ),
    }


def _period_delta(period: str | None) -> timedelta:
    p = str(period or "1mo").strip().lower()
    if p == "max":
        return timedelta(days=3650)
    m = re.fullmatch(r"(\d+)(d|wk|w|mo|y)", p)
    if not m:
        return timedelta(days=30)
    n = int(m.group(1)); unit = m.group(2)
    if unit == "d": return timedelta(days=n)
    if unit in ("w", "wk"): return timedelta(days=7*n)
    if unit == "mo": return timedelta(days=31*n)
    if unit == "y": return timedelta(days=366*n)
    return timedelta(days=30)


def _coerce_utc(value: Any, default: pd.Timestamp) -> pd.Timestamp:
    if value is None:
        return default
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    else:
        ts = ts.tz_convert("UTC")
    return ts


def _resolve_range(period: str | None, start: Any, end: Any) -> tuple[pd.Timestamp, pd.Timestamp]:
    now = pd.Timestamp.now(tz="UTC")
    end_ts = _coerce_utc(end, now + pd.Timedelta(minutes=1))
    delta = pd.Timedelta(_period_delta(period))
    start_ts = _coerce_utc(start, end_ts - delta)
    # yfinance-style `period` calls are generally expected to return recent bars
    # even on weekends. XAU/USD has weekend/session gaps, so over-fetch a small
    # calendar buffer when the caller did not specify an exact start. Indicator
    # code benefits from the extra warmup and explicit start/end calls stay exact.
    if start is None and delta <= pd.Timedelta(days=45):
        start_ts -= pd.Timedelta(days=3)
    if start_ts >= end_ts:
        start_ts = end_ts - pd.Timedelta(days=1)
    return start_ts, end_ts


def _target_rule(interval: str) -> tuple[str, str | None]:
    """Return preferred Dukascopy native base and optional pandas resample rule."""
    i = str(interval or "1d").strip().lower()
    minute = {
        "1m": None, "1min": None,
        "2m": "2min", "2min": "2min",
        "3m": "3min", "3min": "3min",
        "5m": "5min", "5min": "5min",
        "10m": "10min", "10min": "10min",
        "15m": "15min", "15min": "15min",
        "30m": "30min", "30min": "30min",
        "45m": "45min", "45min": "45min",
        "90m": "90min", "90min": "90min",
    }
    if i in minute:
        return "m1", minute[i]
    hour = {
        "60m": None, "1h": None,
        "2h": "2h", "4h": "4h", "8h": "8h",
    }
    if i in hour:
        return "h1", hour[i]
    if i in ("1d", "1day"):
        return "d1", None
    if i in ("1wk", "1w", "1week"):
        return "d1", "7D"
    if i in ("1mo", "1month", "1mn"):
        return "d1", "MS"
    # Safest fallback for unusual intraday requests.
    return "m1", None


def _resample_ohlcv(frame: pd.DataFrame, rule: str) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
    if "Volume" in frame.columns:
        agg["Volume"] = "sum"
    out = frame.resample(rule, origin="start_day").agg(agg).dropna(subset=["Open", "High", "Low", "Close"])
    out.attrs.update(frame.attrs)
    out.attrs["resampled_rule"] = rule
    return out


def _duka_path(granularity: str, base: pd.Timestamp) -> tuple[str, Path]:
    y = int(base.year); m0 = int(base.month) - 1
    if granularity == "m1":
        rel = f"{y:04d}/{m0:02d}/{base.day:02d}/BID_candles_min_1.bi5"
    elif granularity == "h1":
        rel = f"{y:04d}/{m0:02d}/BID_candles_hour_1.bi5"
    elif granularity == "d1":
        rel = f"{y:04d}/BID_candles_day_1.bi5"
    elif granularity == "tick":
        rel = f"{y:04d}/{m0:02d}/{base.day:02d}/{base.hour:02d}h_ticks.bi5"
    else:
        raise ValueError(f"Unsupported Dukascopy granularity: {granularity}")
    return f"{_DUKA_ROOT}/{_DUKA_SYMBOL}/{rel}", DUKA_CACHE / rel


def _cache_ttl(granularity: str, base: pd.Timestamp) -> int:
    now = pd.Timestamp.now(tz="UTC")
    b = base.tz_convert("UTC") if base.tzinfo else base.tz_localize("UTC")
    if granularity == "tick":
        return 5 if (now - b).total_seconds() < 7200 else 60*60*24*30
    if granularity == "m1":
        return 20 if b.date() >= now.date() else 60*60*24*30
    if granularity == "h1":
        return 60 if (b.year, b.month) == (now.year, now.month) else 60*60*24*30
    if granularity == "d1":
        return 600 if b.year == now.year else 60*60*24*30
    return 300


def _download_bi5(url: str, path: Path, ttl: int, timeout: int = 15) -> bytes:
    now = time.time()
    try:
        if path.exists() and path.stat().st_size > 0 and now - path.stat().st_mtime <= ttl:
            return path.read_bytes()
    except Exception:
        pass
    with _CACHE_LOCK:
        if now < _MISS_CACHE.get("cooldown_until", 0):
            return b""
        miss = _MISS_CACHE.get(url)
        if miss and now - miss <= min(max(ttl, 10), 300):
            return b""
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "SwingScorePro/56 free-xau-router"})
    except Exception:
        # If a stale historical cache exists, use it rather than failing analysis.
        try:
            if path.exists() and path.stat().st_size > 0:
                return path.read_bytes()
        except Exception:
            pass
        return b""
    if r.status_code != 200 or not r.content:
        with _CACHE_LOCK:
            _MISS_CACHE[url] = now
            if r.status_code == 429:
                wait = r.headers.get("Retry-After", "")
                cooldown = max(60, int(wait)) if wait.isdigit() else 180
                _MISS_CACHE["cooldown_until"] = max(time.time() + cooldown, _MISS_CACHE.get("cooldown_until", 0))
        return b""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(r.content)
        tmp.replace(path)
    except Exception:
        pass
    return bytes(r.content)


def _lzma_decompress(blob: bytes) -> bytes:
    if not blob:
        return b""
    try:
        return lzma.decompress(blob)
    except Exception:
        try:
            dec = lzma.LZMADecompressor(format=lzma.FORMAT_AUTO)
            return dec.decompress(blob)
        except Exception:
            return b""


def _bar_schema_score(records: list[tuple[int, int, int, int, int, float]], variant: str) -> float:
    if not records:
        return 0.0
    good = 0
    for _, a, b, c, d, _ in records[: min(200, len(records))]:
        if variant == "OCLH":
            o, close, low, high = a, b, c, d
        else:  # OHLC seen in a few third-party descriptions; auto-detect defensively.
            o, high, low, close = a, b, c, d
        if high >= max(o, close) and low <= min(o, close) and high >= low:
            good += 1
    return good / max(1, min(200, len(records)))


def _decode_duka_bars(blob: bytes, base: pd.Timestamp) -> pd.DataFrame:
    raw = _lzma_decompress(blob)
    if not raw or len(raw) < _BAR_STRUCT.size:
        return pd.DataFrame()
    rows = []
    for off in range(0, len(raw) - _BAR_STRUCT.size + 1, _BAR_STRUCT.size):
        rows.append(_BAR_STRUCT.unpack_from(raw, off))
    if not rows:
        return pd.DataFrame()
    variant = "OCLH" if _bar_schema_score(rows, "OCLH") >= _bar_schema_score(rows, "OHLC") else "OHLC"
    idx=[]; vals=[]
    base = base.tz_convert("UTC") if base.tzinfo else base.tz_localize("UTC")
    for sec, a, b, c, d, vol in rows:
        if variant == "OCLH":
            o, close, low, high = a, b, c, d
        else:
            o, high, low, close = a, b, c, d
        o /= _DUKA_PRICE_DIVISOR; high /= _DUKA_PRICE_DIVISOR
        low /= _DUKA_PRICE_DIVISOR; close /= _DUKA_PRICE_DIVISOR
        high = max(high, o, close); low = min(low, o, close)
        if min(o, high, low, close) <= 0:
            continue
        idx.append(base + pd.Timedelta(seconds=int(sec)))
        vals.append((o, high, low, close, float(vol)))
    if not vals:
        return pd.DataFrame()
    out = pd.DataFrame(vals, columns=["Open", "High", "Low", "Close", "Volume"], index=pd.DatetimeIndex(idx))
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out


def _decode_duka_ticks(blob: bytes, base_hour: pd.Timestamp) -> pd.DataFrame:
    raw = _lzma_decompress(blob)
    if not raw or len(raw) < _TICK_STRUCT.size:
        return pd.DataFrame()
    base = base_hour.tz_convert("UTC") if base_hour.tzinfo else base_hour.tz_localize("UTC")
    idx=[]; vals=[]
    for off in range(0, len(raw) - _TICK_STRUCT.size + 1, _TICK_STRUCT.size):
        ms, ask_raw, bid_raw, ask_vol, bid_vol = _TICK_STRUCT.unpack_from(raw, off)
        ask = ask_raw / _DUKA_PRICE_DIVISOR; bid = bid_raw / _DUKA_PRICE_DIVISOR
        if ask <= 0 or bid <= 0:
            continue
        idx.append(base + pd.Timedelta(milliseconds=int(ms)))
        vals.append((bid, ask, (bid + ask) / 2.0, float(bid_vol), float(ask_vol)))
    if not vals:
        return pd.DataFrame()
    return pd.DataFrame(vals, columns=["Bid", "Ask", "Mid", "BidVolume", "AskVolume"], index=pd.DatetimeIndex(idx)).sort_index()


def _chunk_bases(granularity: str, start: pd.Timestamp, end: pd.Timestamp) -> list[pd.Timestamp]:
    start = start.tz_convert("UTC") if start.tzinfo else start.tz_localize("UTC")
    end = end.tz_convert("UTC") if end.tzinfo else end.tz_localize("UTC")
    if granularity == "m1":
        first = start.normalize(); last = end.normalize()
        return list(pd.date_range(first, last, freq="D", tz="UTC"))
    if granularity == "h1":
        first = pd.Timestamp(year=start.year, month=start.month, day=1, tz="UTC")
        last = pd.Timestamp(year=end.year, month=end.month, day=1, tz="UTC")
        return list(pd.date_range(first, last, freq="MS", tz="UTC"))
    if granularity == "d1":
        return [pd.Timestamp(year=y, month=1, day=1, tz="UTC") for y in range(start.year, end.year + 1)]
    return []


def _load_duka_bar_chunk(granularity: str, base: pd.Timestamp) -> pd.DataFrame:
    url, path = _duka_path(granularity, base)
    blob = _download_bi5(url, path, _cache_ttl(granularity, base))
    return _decode_duka_bars(blob, base)


def _load_duka_tick_hour(base_hour: pd.Timestamp) -> pd.DataFrame:
    """Load one Dukascopy tick hour and convert it to OHLCV-ready midpoint ticks."""
    url, path = _duka_path("tick", base_hour)
    blob = _download_bi5(url, path, _cache_ttl("tick", base_hour), timeout=8)
    return _decode_duka_ticks(blob, base_hour)


def _ticks_to_bars(ticks: pd.DataFrame, rule: str = "1min") -> pd.DataFrame:
    """Aggregate Dukascopy midpoint ticks into OHLCV guide bars.

    Volume is bid+ask best-price tick volume from Dukascopy.  It is useful as a
    relative liquidity weight for the stack model, but it is not centralized
    exchange volume.
    """
    if ticks is None or ticks.empty:
        return pd.DataFrame()
    px = pd.to_numeric(ticks.get("Mid"), errors="coerce")
    vol = (
        pd.to_numeric(ticks.get("BidVolume"), errors="coerce").fillna(0.0)
        + pd.to_numeric(ticks.get("AskVolume"), errors="coerce").fillna(0.0)
    )
    work = pd.DataFrame({"Price": px, "Volume": vol}, index=ticks.index).dropna(subset=["Price"])
    if work.empty:
        return pd.DataFrame()
    rs = work.resample(str(rule), origin="start_day")
    out = pd.DataFrame(index=rs["Price"].first().index)
    out["Open"] = rs["Price"].first()
    out["High"] = rs["Price"].max()
    out["Low"] = rs["Price"].min()
    out["Close"] = rs["Price"].last()
    out["Volume"] = rs["Volume"].sum()
    return out.dropna(subset=["Open", "High", "Low", "Close"])


def _ticks_to_m1(ticks: pd.DataFrame) -> pd.DataFrame:
    return _ticks_to_bars(ticks, "1min")


def download_subminute(
    symbol: Any = "XAUUSD",
    interval: str = "5s",
    lookback_hours: float = 6.0,
    start: Any = None,
    end: Any = None,
) -> pd.DataFrame:
    """Return recent XAUUSD 5s/10s/15s/30s bars from Dukascopy tick files.

    This is deliberately a spot-gold-only helper.  Yahoo does not provide the
    same sub-minute history contract, so ordinary equities/futures keep their
    normal provider route instead of being silently proxied.
    """
    clean = normalize_symbol(symbol)
    if not is_spot_gold(clean):
        out = pd.DataFrame()
        out.attrs.update({
            "available": False, "reason": "Sub-minute tick aggregation is currently enabled only for XAUUSD spot.",
            "display_symbol": clean, "yahoo_used": False,
        })
        return out
    rules = {"5s": "5s", "10s": "10s", "15s": "15s", "30s": "30s"}
    key = str(interval or "5s").strip().lower()
    if key not in rules:
        raise ValueError("XAUUSD sub-minute interval must be one of: 5s, 10s, 15s, 30s.")

    now = pd.Timestamp.now(tz="UTC")
    end_ts = _coerce_utc(end, now + pd.Timedelta(seconds=1))
    if start is None:
        hours = max(0.25, min(float(lookback_hours or 6.0), 48.0))
        start_ts = end_ts - pd.Timedelta(hours=hours)
    else:
        start_ts = _coerce_utc(start, end_ts - pd.Timedelta(hours=6))
    # Avoid accidental multi-day tick explosions from a UI typo.  Two days of
    # 5-second guides is already far more than the Bounce Ladder needs.
    if end_ts - start_ts > pd.Timedelta(hours=48):
        start_ts = end_ts - pd.Timedelta(hours=48)
    if start_ts >= end_ts:
        return pd.DataFrame()

    first_hour = start_ts.floor("h")
    last_hour = end_ts.floor("h")
    hours = list(pd.date_range(first_hour, last_hour, freq="h", tz="UTC"))
    frames = []
    workers = min(6, max(1, len(hours)))
    if workers <= 1:
        for h in hours:
            try:
                x = _load_duka_tick_hour(h)
                if x is not None and not x.empty:
                    frames.append(x)
            except Exception:
                pass
    else:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="duka-xau-submin") as pool:
            futs = {pool.submit(_load_duka_tick_hour, h): h for h in hours}
            for fut in as_completed(futs):
                try:
                    x = fut.result()
                    if x is not None and not x.empty:
                        frames.append(x)
                except Exception:
                    pass
    if not frames:
        out = pd.DataFrame()
        out.attrs.update({"available": False, "reason": "No Dukascopy ticks were available for the requested window."})
        return out

    ticks = pd.concat(frames).sort_index()
    ticks = ticks[~ticks.index.duplicated(keep="last")]
    ticks = ticks.loc[(ticks.index >= start_ts) & (ticks.index < end_ts)]
    out = _ticks_to_bars(ticks, rules[key])
    out.attrs.update({
        "available": not out.empty, "data_source": "Dukascopy public XAUUSD ticks",
        "display_symbol": "XAUUSD", "provider_symbol": _DUKA_SYMBOL,
        "interval": key, "yahoo_used": False, "asset_type": "SPOT_METAL",
        "volume_note": "Bid+ask best-price tick volume proxy, not centralized exchange volume.",
    })
    return out


def _load_current_day_m1(start_ts: pd.Timestamp, end_ts: pd.Timestamp) -> pd.DataFrame:
    """Build the unfinished UTC day from public hourly tick files.

    Dukascopy's daily M1 aggregate is a completed-period file, so the current
    day may legitimately be absent. This path keeps live/recent XAUUSD draws
    populated without switching providers or fabricating bars.
    """
    now = pd.Timestamp.now(tz="UTC")
    day = now.normalize()
    lo = max(start_ts, day)
    hi = min(end_ts, now + pd.Timedelta(minutes=1))
    if hi <= lo:
        return pd.DataFrame()
    first_hour = lo.floor("h")
    last_hour = hi.floor("h")
    hours = list(pd.date_range(first_hour, last_hour, freq="h", tz="UTC"))
    tick_frames = []
    workers = min(4, len(hours))
    if workers <= 1:
        for h in hours:
            x = _load_duka_tick_hour(h)
            if x is not None and not x.empty:
                tick_frames.append(x)
    else:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="duka-xau-tick") as pool:
            futs = {pool.submit(_load_duka_tick_hour, h): h for h in hours}
            for fut in as_completed(futs):
                try:
                    x = fut.result()
                    if x is not None and not x.empty:
                        tick_frames.append(x)
                except Exception:
                    pass
    if not tick_frames:
        return pd.DataFrame()
    ticks = pd.concat(tick_frames).sort_index()
    ticks = ticks[~ticks.index.duplicated(keep="last")]
    ticks = ticks.loc[(ticks.index >= lo) & (ticks.index < hi)]
    return _ticks_to_m1(ticks)


def _load_duka_m1_range(start_ts: pd.Timestamp, end_ts: pd.Timestamp) -> pd.DataFrame:
    """Load M1 including the unfinished current UTC day from ticks."""
    now = pd.Timestamp.now(tz="UTC")
    today = now.normalize()
    frames = []

    completed_end = min(end_ts, today)
    if start_ts < completed_end:
        # End just before today's boundary so _chunk_bases cannot request the
        # still-unpublished current-day aggregate.
        bases = _chunk_bases("m1", start_ts, completed_end - pd.Timedelta(microseconds=1))
        workers = min(5, len(bases))
        if workers <= 2:
            for b in bases:
                x = _load_duka_bar_chunk("m1", b)
                if x is not None and not x.empty:
                    frames.append(x)
        else:
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="duka-xau-m1") as pool:
                futs = {pool.submit(_load_duka_bar_chunk, "m1", b): b for b in bases}
                for fut in as_completed(futs):
                    try:
                        x = fut.result()
                        if x is not None and not x.empty:
                            frames.append(x)
                    except Exception:
                        pass

    if end_ts > today and start_ts < now + pd.Timedelta(minutes=1):
        cur = _load_current_day_m1(start_ts, end_ts)
        if cur is not None and not cur.empty:
            frames.append(cur)

    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames).sort_index()
    out = out[~out.index.duplicated(keep="last")]
    return out.loc[(out.index >= start_ts) & (out.index < end_ts)]


def _load_duka_h1_range(start_ts: pd.Timestamp, end_ts: pd.Timestamp) -> pd.DataFrame:
    """Load H1, synthesizing the unfinished current month from M1."""
    now = pd.Timestamp.now(tz="UTC")
    month_start = pd.Timestamp(year=now.year, month=now.month, day=1, tz="UTC")
    frames = []

    completed_end = min(end_ts, month_start)
    if start_ts < completed_end:
        bases = _chunk_bases("h1", start_ts, completed_end - pd.Timedelta(microseconds=1))
        for b in bases:
            x = _load_duka_bar_chunk("h1", b)
            if x is not None and not x.empty:
                frames.append(x)

    if end_ts > month_start and start_ts < now + pd.Timedelta(hours=1):
        lo = max(start_ts, month_start)
        m1 = _load_duka_m1_range(lo, end_ts)
        if not m1.empty:
            frames.append(_resample_ohlcv(m1, "1h"))

    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames).sort_index()
    out = out[~out.index.duplicated(keep="last")]
    return out.loc[(out.index >= start_ts) & (out.index < end_ts)]


def _load_duka_d1_range(start_ts: pd.Timestamp, end_ts: pd.Timestamp) -> pd.DataFrame:
    """Load D1, synthesizing the unfinished current year from H1/M1."""
    now = pd.Timestamp.now(tz="UTC")
    year_start = pd.Timestamp(year=now.year, month=1, day=1, tz="UTC")
    frames = []

    completed_end = min(end_ts, year_start)
    if start_ts < completed_end:
        bases = _chunk_bases("d1", start_ts, completed_end - pd.Timedelta(microseconds=1))
        for b in bases:
            x = _load_duka_bar_chunk("d1", b)
            if x is not None and not x.empty:
                frames.append(x)

    if end_ts > year_start and start_ts < now + pd.Timedelta(days=1):
        lo = max(start_ts, year_start)
        h1 = _load_duka_h1_range(lo, end_ts)
        if not h1.empty:
            frames.append(_resample_ohlcv(h1, "1D"))

    if not frames:
        return pd.DataFrame()
    out = pd.concat(frames).sort_index()
    out = out[~out.index.duplicated(keep="last")]
    return out.loc[(out.index >= start_ts) & (out.index < end_ts)]


def _dukascopy_xau_download(*, period="1mo", interval="1d", start=None, end=None, timeout=15, **kwargs) -> pd.DataFrame:
    start_ts, end_ts = _resolve_range(period, start, end)
    granularity, rule = _target_rule(interval)
    cache_key = f"DUKA:XAU:{granularity}:{rule}:{start_ts.isoformat()}:{end_ts.isoformat()}"
    ttl = 20 if granularity == "m1" else 60 if granularity == "h1" else 600
    with _CACHE_LOCK:
        row = _FRAME_CACHE.get(cache_key)
        if row and time.time() - row[0] <= ttl:
            return row[1].copy()

    if granularity == "m1":
        df = _load_duka_m1_range(start_ts, end_ts)
    elif granularity == "h1":
        df = _load_duka_h1_range(start_ts, end_ts)
    elif granularity == "d1":
        df = _load_duka_d1_range(start_ts, end_ts)
    else:
        df = pd.DataFrame()
    if df is None or df.empty:
        return pd.DataFrame()
    if rule and not df.empty:
        df = _resample_ohlcv(df, rule)
    df.attrs.update({
        "data_source": "Dukascopy public XAUUSD",
        "display_symbol": "XAUUSD",
        "provider_symbol": _DUKA_SYMBOL,
        "provider_granularity": granularity,
        "yahoo_used": False,
        "futures_proxy_used": False,
        "paid_provider_required": False,
        "volume_is_provider_liquidity_proxy": True,
        "volume_note": "Dukascopy best-price tick volume proxy; not centralized exchange volume.",
    })
    with _CACHE_LOCK:
        _FRAME_CACHE[cache_key] = (time.time(), df.copy())
    return df


def _to_utc_string(value: Any) -> str | None:
    if value is None:
        return None
    try:
        ts = pd.Timestamp(value)
        if ts.tzinfo is None: ts = ts.tz_localize("UTC")
        else: ts = ts.tz_convert("UTC")
        return ts.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(value)


def _td_interval_and_resample(interval: str) -> tuple[str, str | None]:
    i = str(interval or "1d").strip().lower()
    direct = {
        "1m":"1min","1min":"1min","5m":"5min","5min":"5min",
        "15m":"15min","15min":"15min","30m":"30min","30min":"30min",
        "45m":"45min","45min":"45min","60m":"1h","1h":"1h",
        "2h":"2h","4h":"4h","8h":"8h","1d":"1day","1day":"1day",
        "1wk":"1week","1w":"1week","1week":"1week","1mo":"1month","1month":"1month",
    }
    if i in direct: return direct[i], None
    synth = {"2m":("1min","2min"),"3m":("1min","3min"),"10m":("5min","10min"),"90m":("30min","90min")}
    return synth.get(i, ("1min", None))


def _interval_seconds(interval: str) -> int:
    x = str(interval).lower()
    if x.endswith("min"):
        try: return int(x[:-3]) * 60
        except Exception: return 60
    if x.endswith("h"):
        try: return int(x[:-1]) * 3600
        except Exception: return 3600
    return {"1day":86400,"1week":604800,"1month":2592000}.get(x, 60)


def _twelve_xau_download(*, period="1mo", interval="1d", start=None, end=None, timeout=12, **kwargs) -> pd.DataFrame:
    """Free fallback only. Primary V56 XAUUSD history is Dukascopy."""
    td_interval, resample_rule = _td_interval_and_resample(interval)
    now = datetime.now(timezone.utc)
    start_s = _to_utc_string(start) or _to_utc_string(now - _period_delta(period))
    end_s = _to_utc_string(end) or _to_utc_string(now + timedelta(minutes=1))
    seconds = max(_interval_seconds(td_interval), 60)
    try:
        span = max(1, (pd.Timestamp(end_s) - pd.Timestamp(start_s)).total_seconds())
        outputsize = max(50, min(5000, int(math.ceil(span / seconds)) + 10))
    except Exception:
        outputsize = 5000
    key = _twelve_key()
    params = {
        "symbol": _TWELVE_SYMBOL, "interval": td_interval, "apikey": key,
        "outputsize": outputsize, "order": "asc", "timezone": "UTC", "format": "JSON",
        "start_date": start_s, "end_date": end_s,
    }
    r = requests.get("https://api.twelvedata.com/time_series", params=params, timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"Twelve Data HTTP {r.status_code}: {r.text[:180]}")
    payload = r.json()
    if str(payload.get("status", "ok")).lower() == "error" or not isinstance(payload.get("values"), list):
        raise RuntimeError(f"Twelve Data XAU/USD: {payload.get('message') or payload.get('code') or 'no values'}")
    df = pd.DataFrame(payload.get("values", []))
    if df.empty:
        return df
    df = df.rename(columns={"datetime":"Date","open":"Open","high":"High","low":"Low","close":"Close","volume":"Volume"})
    idx = pd.to_datetime(df.pop("Date"), utc=True, errors="coerce")
    df.index = idx
    for col in ("Open","High","Low","Close","Volume"):
        if col in df.columns: df[col] = pd.to_numeric(df[col], errors="coerce")
    wanted = [c for c in ("Open","High","Low","Close","Volume") if c in df.columns]
    df = df[wanted].dropna(subset=["Open","High","Low","Close"]).sort_index()
    if resample_rule:
        df = _resample_ohlcv(df, resample_rule)
    df.attrs.update({
        "data_source":"Twelve Data XAU/USD demo fallback", "display_symbol":"XAUUSD",
        "provider_symbol":_TWELVE_SYMBOL, "yahoo_used":False, "futures_proxy_used":False,
        "paid_provider_required":False,
    })
    return df


def _oanda_count_for_request(period="1mo", interval="1d", start=None, end=None) -> int:
    try:
        start_ts, end_ts = _resolve_range(period, start, end)
        sec = max(1, _interval_seconds(_td_interval_and_resample(interval)[0]))
        return max(80, min(5000, int(math.ceil((end_ts-start_ts).total_seconds()/sec)) + 30))
    except Exception:
        return 800


def _xau_free_download(*, period="1mo", interval="1d", start=None, end=None, **kwargs) -> pd.DataFrame:
    """OANDA primary, then volume-capable Dukascopy, Tiingo FX, Twelve; never Yahoo.

    Dukascopy stays ahead of Tiingo for historical bars because its feed includes
    a useful decentralized tick-volume proxy. Tiingo FX remains a strong price/
    structure fallback and COMEX GC is the centralized volume confirmation layer.
    """
    if oanda_configured():
        try:
            odf = oanda_xau_candles(interval=interval, count=_oanda_count_for_request(period, interval, start, end))
            if odf is not None and not odf.empty:
                start_ts, end_ts = _resolve_range(period, start, end)
                odf = odf.loc[(odf.index >= start_ts) & (odf.index <= end_ts)].copy()
                if not odf.empty:
                    return odf
        except Exception:
            pass
    primary_error = ""
    try:
        df = _dukascopy_xau_download(period=period, interval=interval, start=start, end=end, **kwargs)
        if df is not None and not df.empty:
            return df
        primary_error = "Dukascopy returned no bars"
    except Exception as exc:
        primary_error = f"Dukascopy {type(exc).__name__}: {exc}"
    if tiingo_configured():
        try:
            df = _tiingo_fx_candles(period=period, interval=interval, start=start, end=end)
            if df is not None and not df.empty:
                df.attrs["primary_provider_error"] = primary_error
                return df
        except Exception as exc:
            primary_error = (primary_error + f"; Tiingo FX {type(exc).__name__}: {exc}").strip("; ")
    try:
        df = _twelve_xau_download(period=period, interval=interval, start=start, end=end, **kwargs)
        if df is not None and not df.empty:
            df.attrs["primary_provider_error"] = primary_error
            return df
    except Exception as exc:
        primary_error = (primary_error + f"; Twelve {type(exc).__name__}: {exc}").strip("; ")
    out = pd.DataFrame()
    out.attrs.update({"data_source":"XAUUSD providers unavailable","primary_provider_error":primary_error,"yahoo_used":False})
    return out


def _duka_latest_tick(max_hours: int = 4) -> dict | None:
    now = pd.Timestamp.now(tz="UTC").floor("h")
    best = None
    for h in range(max(1, int(max_hours))):
        base = now - pd.Timedelta(hours=h)
        url, path = _duka_path("tick", base)
        blob = _download_bi5(url, path, 5 if h == 0 else _cache_ttl("tick", base), timeout=7)
        ticks = _decode_duka_ticks(blob, base)
        if ticks.empty:
            continue
        row = ticks.iloc[-1]; ts = ticks.index[-1]
        best = {
            "price": float(row["Mid"]), "bid": float(row["Bid"]), "ask": float(row["Ask"]),
            "bid_volume": float(row["BidVolume"]), "ask_volume": float(row["AskVolume"]),
            "timestamp": pd.Timestamp(ts).isoformat(), "source": "Dukascopy public XAUUSD tick",
            "provider": "Dukascopy public datafeed", "yahoo_used": False, "paid_provider_required": False,
        }
        break
    return best


def _duka_latest_bar(max_days: int = 5) -> dict | None:
    now = pd.Timestamp.now(tz="UTC")
    for d in range(max(1, int(max_days))):
        day = (now - pd.Timedelta(days=d)).normalize()
        frame = _load_duka_bar_chunk("m1", day)
        if frame.empty:
            continue
        # Do not accept a future bar from a malformed cache.
        frame = frame.loc[frame.index <= now + pd.Timedelta(minutes=1)]
        if frame.empty:
            continue
        row = frame.iloc[-1]; ts = frame.index[-1]
        return {
            "price": float(row["Close"]), "timestamp": pd.Timestamp(ts).isoformat(),
            "source": "Dukascopy public XAUUSD last 1m close", "provider": "Dukascopy public datafeed",
            "volume": float(row.get("Volume", 0.0)), "yahoo_used": False, "paid_provider_required": False,
        }
    return None


def spot_gold_latest(extra_secrets: dict | None = None, cache_seconds: int = 5) -> dict:
    """Return non-Yahoo XAUUSD, preferring OANDA then Tiingo FX then public fallbacks."""
    cache_key = "XAUUSD:LIVE_ROUTER"
    ttl = max(2, int(cache_seconds))
    with _CACHE_LOCK:
        row = _PRICE_CACHE.get(cache_key)
        if row and time.time() - row[0] <= ttl:
            return dict(row[1])

    out = None
    if oanda_configured(extra_secrets):
        try:
            orow = oanda_xau_latest(extra_secrets)
            if orow.get("available") and float(orow.get("price") or 0) > 0:
                out = {
                    "price": float(orow.get("price")), "bid": orow.get("bid"), "ask": orow.get("ask"),
                    "timestamp": orow.get("timestamp"), "source": orow.get("source", "OANDA v20 XAU_USD"),
                    "provider": "OANDA", "yahoo_used": False, "paid_provider_required": True,
                }
        except Exception:
            out = None
    if False and not out and tiingo_configured(extra_secrets):
        try:
            trow = tiingo_fx_latest(extra_secrets)
            if trow.get("available") and float(trow.get("price") or 0) > 0:
                out = dict(trow)
        except Exception:
            out = None
    if not out:
        out = _duka_latest_tick(max_hours=4)
    if not out:
        out = _duka_latest_bar(max_days=5)
    if out:
        with _CACHE_LOCK:
            _PRICE_CACHE[cache_key] = (time.time(), dict(out))
        return out

    # Free fallback only; no paid subscription is needed for the primary route.
    try:
        r = requests.get(
            "https://api.twelvedata.com/price",
            params={"symbol": _TWELVE_SYMBOL, "apikey": _twelve_key(extra_secrets)}, timeout=6,
        )
        if r.status_code == 200:
            payload = r.json(); price = payload.get("price")
            if price and float(price) > 0:
                out = {
                    "price": float(price), "timestamp": datetime.now(timezone.utc).isoformat(),
                    "source": "Twelve Data XAU/USD demo fallback", "provider": "Twelve Data demo",
                    "yahoo_used": False, "paid_provider_required": False,
                }
                with _CACHE_LOCK:
                    _PRICE_CACHE[cache_key] = (time.time(), dict(out))
                return out
    except Exception:
        pass
    return {
        "price":0.0, "timestamp":None, "source":"XAU/USD live feeds unavailable", "provider":"None",
        "yahoo_used":False, "paid_provider_required":False,
    }


def _single_symbol_download(symbol: Any, *args, **kwargs):
    clean = normalize_symbol(symbol)
    if is_spot_gold(clean):
        return _xau_free_download(
            period=kwargs.get("period", "1mo"), interval=kwargs.get("interval", "1d"),
            start=kwargs.get("start"), end=kwargs.get("end"),
        )
    # CME/COMEX futures: subscribed Databento OHLCV first; legacy Yahoo only
    # when data, entitlement, cost approval, or roll validation is unavailable.
    try:
        from subscription_data_router import resolve_future_symbol, fetch_futures_ohlcv
        if resolve_future_symbol(clean)[1]:
            _frame=fetch_futures_ohlcv(clean, period=kwargs.get('period','5d'),
                interval=kwargs.get('interval','1d'),start=kwargs.get('start'),end=kwargs.get('end'))
            if _frame is not None and not _frame.empty:
                return _frame
    except Exception:
        pass
    # Direct Databento symbols must not be routed to Yahoo under a foreign
    # ticker syntax. Legacy =F aliases retain their Yahoo fallback.
    try:
        from subscription_data_router import resolve_future_symbol
        if resolve_future_symbol(clean)[1] and not clean.endswith('=F'):
            return pd.DataFrame()
    except ImportError:
        pass
    if is_crypto_symbol(clean) and tiingo_configured():
        crypto = _tiingo_crypto_candles(
            clean, period=kwargs.get("period", "1mo"), interval=kwargs.get("interval", "1d"),
            start=kwargs.get("start"), end=kwargs.get("end"),
        )
        if crypto is not None and not crypto.empty:
            return crypto
    if _yf is None:
        raise ModuleNotFoundError("yfinance is required for non-XAUUSD symbols. Install requirements.txt.")
    out = _yf.download(clean, *args, **kwargs)
    # Attach routing metadata without changing yfinance's dataframe shape.
    try:
        if isinstance(out, pd.DataFrame):
            out.attrs.update({
                "data_source": "Yahoo Finance / yfinance", "display_symbol": clean,
                "provider_symbol": clean, "yahoo_used": True, "futures_proxy_used": False,
                "asset_type": "GOLD_FUTURES" if is_yahoo_gold_futures(clean) else ("CRYPTO" if is_crypto_symbol(clean) else "YAHOO_SYMBOL"),
            })
    except Exception:
        pass
    return out


_CLOSE_INTERVAL_SECONDS = {
    "1m": 60, "2m": 120, "3m": 180, "5m": 300, "10m": 600,
    "15m": 900, "30m": 1800, "60m": 3600, "1h": 3600,
    "2h": 7200, "4h": 14400, "1d": 86400, "1day": 86400,
}


def _last_completed_close_from_frame(frame: pd.DataFrame, interval: str) -> tuple[float, Any] | None:
    """Return the most recent *completed* bar close from a provider frame."""
    if frame is None or frame.empty:
        return None
    try:
        x = frame.copy()
        if isinstance(x.columns, pd.MultiIndex):
            # yfinance may return either (Price,Ticker) or (Ticker,Price).
            close_candidates = []
            for col in x.columns:
                parts = [str(v).lower() for v in (col if isinstance(col, tuple) else (col,))]
                if "close" in parts:
                    close_candidates.append(col)
            if not close_candidates:
                return None
            close = pd.to_numeric(x[close_candidates[0]], errors="coerce")
        else:
            if "Close" not in x.columns:
                cmap = {str(c).lower(): c for c in x.columns}
                if "close" not in cmap:
                    return None
                close = pd.to_numeric(x[cmap["close"]], errors="coerce")
            else:
                close = pd.to_numeric(x["Close"], errors="coerce")
        close = close.dropna()
        if close.empty:
            return None
        # Do not use a still-forming final bar as a "closing" fallback.
        if isinstance(close.index, pd.DatetimeIndex):
            now = pd.Timestamp.now(tz="UTC")
            sec = int(_CLOSE_INTERVAL_SECONDS.get(str(interval or "").lower(), 0) or 0)
            while len(close) > 1 and sec > 0:
                ts = pd.Timestamp(close.index[-1])
                ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
                if now >= ts + pd.Timedelta(seconds=sec):
                    break
                close = close.iloc[:-1]
            if close.empty:
                return None
        price = float(close.iloc[-1])
        if not math.isfinite(price) or price <= 0:
            return None
        return price, close.index[-1]
    except Exception:
        return None


def latest_completed_close(symbol: Any, extra_secrets: dict | None = None) -> dict:
    """Universal non-live fallback used by both risk and monitoring tools.

    Equities/futures prefer the last completed daily close (the most familiar
    "previous close"). 24/7 crypto and spot gold prefer the freshest completed
    intraday close first, because they do not share the U.S. equity closing bell.
    """
    sym = normalize_symbol(symbol)
    continuous = bool(is_crypto_symbol(sym) or is_spot_gold(sym))
    attempts = (
        [("1m", "2d"), ("5m", "7d"), ("1d", "30d")]
        if continuous else
        [("1d", "10d"), ("5m", "7d"), ("1m", "2d")]
    )
    for interval, period in attempts:
        try:
            frame = _single_symbol_download(
                sym, period=period, interval=interval,
                prepost=True, progress=False, auto_adjust=True,
            )
            got = _last_completed_close_from_frame(frame, interval)
            if not got:
                continue
            price, ts = got
            provider = str((getattr(frame, "attrs", {}) or {}).get("data_source") or "historical market data")
            return {
                "available": True, "symbol": sym, "price": price,
                "timestamp": pd.Timestamp(ts).isoformat() if ts is not None else None,
                "source": f"Most recent completed {interval} close · {provider}",
                "provider": provider, "stale": True, "fallback_close": True,
                "history_interval": interval,
                "asset_type": "CRYPTO" if is_crypto_symbol(sym) else ("SPOT_METAL" if is_spot_gold(sym) else ("GOLD_FUTURES" if is_yahoo_gold_futures(sym) else "YAHOO_SYMBOL")),
                "market_hours": "24/7" if is_crypto_symbol(sym) else None,
                "note": "No usable live/current quote was available, so the app is using the most recent completed close. Manual pricing remains available and takes priority when selected/entered as a fallback.",
            }
        except Exception:
            continue
    return {"available": False, "symbol": sym, "price": 0.0, "timestamp": None,
            "source": "No completed close available", "provider": "None",
            "stale": True, "fallback_close": True}


def download(tickers=None, *args, **kwargs):
    """Drop-in yf.download replacement with free XAUUSD routing."""
    symbols = tickers if tickers is not None else kwargs.pop("tickers", None)
    if isinstance(symbols, str):
        split = [s for s in re.split(r"[ ,]+", symbols.strip()) if s]
        if len(split) <= 1:
            return _single_symbol_download(symbols, *args, **kwargs)
        symbols = split
    if isinstance(symbols, (list, tuple, set)):
        syms = list(symbols)
        if not any(is_spot_gold(s) or is_crypto_symbol(s) or data_route(s).get("asset_type") in ("COMEX_FUTURES", "CME_GROUP_FUTURES") for s in syms):
            if _yf is None:
                raise ModuleNotFoundError("yfinance is required for non-XAUUSD symbols. Install requirements.txt.")
            return _yf.download(syms, *args, **kwargs)
        frames = {}
        for s in syms:
            try: frames[normalize_symbol(s)] = _single_symbol_download(s, *args, **kwargs)
            except Exception: frames[normalize_symbol(s)] = pd.DataFrame()
        nonempty = {k:v for k,v in frames.items() if v is not None and not v.empty}
        if not nonempty:
            return pd.DataFrame()
        group_by = str(kwargs.get("group_by", "column")).lower()
        if group_by == "ticker":
            return pd.concat(nonempty, axis=1)
        out = pd.concat(nonempty, axis=1)
        try: out = out.swaplevel(0, 1, axis=1).sort_index(axis=1, level=0)
        except Exception: pass
        return out
    return _single_symbol_download(symbols, *args, **kwargs)


class _SpotGoldTicker:
    def __init__(self, symbol="XAUUSD"):
        self.symbol = "XAUUSD"

    def history(self, period="1mo", interval="1d", start=None, end=None, **kwargs):
        return _xau_free_download(period=period, interval=interval, start=start, end=end)

    @property
    def fast_info(self):
        q = spot_gold_latest(); p = float(q.get("price") or 0)
        if p <= 0:
            close_row = latest_completed_close("XAUUSD")
            if close_row.get("available"):
                q = close_row; p = float(close_row.get("price") or 0)
        return {"last_price":p, "lastPrice":p, "currency":"USD", "exchange":str(q.get("provider") or q.get("source") or "XAUUSD routed feed"), "source":q.get("source"), "stale":bool(q.get("stale",False)), "fallback_close":bool(q.get("fallback_close",False))}

    @property
    def info(self):
        return {
            "symbol":"XAUUSD", "shortName":"Gold Spot / US Dollar", "longName":"Gold Spot / US Dollar",
            "quoteType":"COMMODITY", "currency":"USD", "exchange":str(spot_gold_provider_status().get("live_provider") or "XAUUSD routed feed"),
        }

    @property
    def options(self): return ()

    @property
    def calendar(self): return {}

    def get_earnings_dates(self, *args, **kwargs): return pd.DataFrame()

    @property
    def earnings_dates(self): return pd.DataFrame()

    def option_chain(self, *args, **kwargs):
        raise ValueError("XAUUSD spot does not expose an equity options chain. No futures/equity proxy is substituted.")


class _CryptoTicker:
    def __init__(self, symbol):
        self.symbol = normalize_symbol(symbol)

    def history(self, period="1mo", interval="1d", start=None, end=None, **kwargs):
        return _single_symbol_download(self.symbol, period=period, interval=interval, start=start, end=end, **kwargs)

    @property
    def fast_info(self):
        q = tiingo_crypto_latest(self.symbol) if tiingo_configured() else {"available": False}
        p = float(q.get("price") or 0)
        if p <= 0 and _yf is not None:
            try:
                fi = getattr(_yf.Ticker(self.symbol), "fast_info", {}) or {}
                p = float(fi.get("last_price") or fi.get("lastPrice") or 0)
            except Exception:
                p = 0.0
        if p <= 0:
            close_row = latest_completed_close(self.symbol)
            if close_row.get("available"):
                q = close_row; p = float(close_row.get("price") or 0)
        parts = _crypto_parts(self.symbol) or (self.symbol, "USD")
        return {"last_price": p, "lastPrice": p, "currency": parts[1], "exchange": str(q.get("provider") or "Crypto 24/7"), "source": q.get("source"), "stale": bool(q.get("stale", False))}

    @property
    def info(self):
        parts = _crypto_parts(self.symbol) or (self.symbol, "USD")
        return {"symbol": self.symbol, "shortName": self.symbol, "longName": self.symbol,
                "quoteType": "CRYPTOCURRENCY", "currency": parts[1], "exchange": "Crypto 24/7"}

    @property
    def options(self): return ()
    @property
    def calendar(self): return {}


class _FallbackTicker:
    """Thin yfinance proxy that adds a non-zero historical close fallback to fast_info."""
    def __init__(self, symbol, *args, **kwargs):
        if _yf is None:
            raise ModuleNotFoundError("yfinance is required for this symbol. Install requirements.txt.")
        self.symbol = normalize_symbol(symbol)
        self._inner = _yf.Ticker(self.symbol, *args, **kwargs)

    @property
    def fast_info(self):
        try:
            fi = getattr(self._inner, "fast_info", {}) or {}
            for key in ("last_price", "lastPrice"):
                try:
                    value = fi.get(key) if hasattr(fi, "get") else fi[key]
                    if value is not None and float(value) > 0:
                        return fi
                except Exception:
                    pass
        except Exception:
            fi = {}
        close_row = latest_completed_close(self.symbol)
        if close_row.get("available") and float(close_row.get("price") or 0) > 0:
            p = float(close_row.get("price"))
            return {
                "last_price": p, "lastPrice": p,
                "source": close_row.get("source"), "provider": close_row.get("provider"),
                "stale": True, "fallback_close": True,
            }
        return fi

    def __getattr__(self, name):
        return getattr(self._inner, name)


def Ticker(symbol, *args, **kwargs):
    clean = normalize_symbol(symbol)
    if is_spot_gold(clean):
        return _SpotGoldTicker(clean)
    if is_crypto_symbol(clean):
        return _CryptoTicker(clean)
    if _yf is None:
        raise ModuleNotFoundError("yfinance is required for non-XAUUSD symbols. Install requirements.txt.")
    return _FallbackTicker(clean, *args, **kwargs)


def __getattr__(name: str):
    if _yf is None:
        raise AttributeError(name)
    return getattr(_yf, name)
