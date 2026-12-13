from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import time

import pandas as pd
import requests
import market_data as yf
from market_data import is_spot_gold, is_yahoo_gold_futures, is_crypto_symbol, normalize_symbol, spot_gold_latest, tiingo_crypto_latest, latest_completed_close
try:
    from premium_market_data import massive_configured, massive_stock_latest
except Exception:
    def massive_configured(*args, **kwargs): return False
    def massive_stock_latest(*args, **kwargs): return {"available": False}

from swing_engine import market_session, _tiingo_latest_overnight

NY = ZoneInfo("America/New_York")
BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
CACHE = DATA / "current_price_cache.json"
DATA.mkdir(exist_ok=True)


def _num(value, default=0.0):
    try:
        out = float(value)
        return out if pd.notna(out) else default
    except Exception:
        return default


def _load_cache():
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(data):
    try:
        tmp = CACHE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(CACHE)
    except Exception:
        pass


def _timestamp(value):
    try:
        ts = pd.Timestamp(value)
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        return ts.tz_convert(NY)
    except Exception:
        return pd.Timestamp.now(tz=NY)


def _age_seconds(value) -> float:
    try:
        return max(0.0, (pd.Timestamp.now(tz=NY) - _timestamp(value)).total_seconds())
    except Exception:
        return 1e9


def _candidate(price, source, timestamp, session, note=""):
    p = _num(price)
    if p <= 0:
        return None
    ts = _timestamp(timestamp)
    return {
        "price": round(p, 6),
        "source": str(source),
        "timestamp": ts.isoformat(timespec="seconds"),
        "age_seconds": round(_age_seconds(ts), 1),
        "session": session,
        "note": str(note or ""),
    }


def _tiingo_equity_latest(ticker: str, token: str):
    """Tiingo stock snapshot fallback for 4 AM-8 PM ET.

    Prefer the production IEX endpoint. If the account is using Tiingo's derived
    reference-price route, tngoLast remains usable without a full IEX TOPS license.
    The consolidated-equity beta endpoint is retained as a secondary fallback.
    """
    if not token:
        return None
    headers = {"Authorization": f"Token {token}"}
    endpoints = [
        (f"https://api.tiingo.com/iex/{ticker}", "Tiingo IEX/reference price"),
        (f"https://api.tiingo.com/tiingo/equity/intraday/{ticker}", "Tiingo consolidated reference price"),
    ]
    for url, label in endpoints:
        try:
            r = requests.get(url, headers=headers, timeout=6)
            if r.status_code != 200:
                continue
            payload = r.json()
            row = payload[0] if isinstance(payload, list) and payload else payload if isinstance(payload, dict) else {}
            if not row:
                continue
            price = (row.get("tngoLast") or row.get("last") or row.get("lastPrice")
                     or row.get("mid") or row.get("lqRefPrice"))
            ts = (row.get("timestamp") or row.get("lastSaleTimestamp")
                  or row.get("quoteTimestamp") or row.get("lastSaleTimestamp"))
            if price is not None:
                return price, ts or datetime.now(NY), label
        except Exception:
            continue
    return None


def tiingo_equity_latest(ticker: str, token: str):
    return _tiingo_equity_latest(ticker, token)


def _yahoo_extended_latest(ticker: str):
    """Best-effort Yahoo 1-minute extended-hours price for 4 AM-8 PM ET."""
    if is_spot_gold(ticker):
        return None
    try:
        t = yf.Ticker(ticker)
        frame = t.history(period="1d", interval="1m", prepost=True, auto_adjust=True)
        if frame is not None and not frame.empty and "Close" in frame.columns:
            close = pd.to_numeric(frame["Close"], errors="coerce").dropna()
            if not close.empty:
                idx = close.index[-1]
                return float(close.iloc[-1]), _timestamp(idx), "Yahoo extended 1m"
    except Exception:
        pass
    return None


def _yahoo_snapshot_latest(ticker: str):
    """Fallback Yahoo snapshot used for futures and when 1m history is sparse."""
    if is_spot_gold(ticker):
        return None
    try:
        t = yf.Ticker(ticker)
        fi = getattr(t, "fast_info", {}) or {}
        price = fi.get("last_price") or fi.get("lastPrice")
        if price and float(price) > 0:
            return float(price), pd.Timestamp.now(tz=NY), "Yahoo snapshot"
    except Exception:
        pass
    return None


def resolve_current_price(
    ticker: str,
    manual_price: float = 0.0,
    mode: str = "Prefer live; manual fallback",
    live_quote: dict | None = None,
    secrets: dict | None = None,
    cache_seconds: int = 5,
) -> dict:
    """
    Resolve the price used by risk calculations.

    Modes:
      - Prefer live; manual fallback
      - Live only
      - Manual only

    True 8 PM-4 AM ET data is attempted through Tiingo BOATS when configured.
    Yahoo extended 1-minute data is used only during 4 AM-8 PM ET; it is not
    presented as a true overnight feed.
    """
    ticker = normalize_symbol(str(ticker or "").upper().strip())
    xau_spot = is_spot_gold(ticker)
    yahoo_gold_futures = is_yahoo_gold_futures(ticker)
    if xau_spot:
        ticker = "XAUUSD"
    crypto_asset = is_crypto_symbol(ticker)
    session = "XAU/USD SPOT" if xau_spot else ("CRYPTO 24/7" if crypto_asset else ("GOLD FUTURES" if yahoo_gold_futures else market_session()))
    manual = _num(manual_price)
    mode = str(mode or "Prefer live; manual fallback")
    secrets = secrets or {}

    if mode == "Manual only":
        c = _candidate(manual, "Manual current price", datetime.now(NY), session, "Entered by user; auto-refresh disabled for price.")
        if c:
            return {**c, "available": True, "is_manual": True, "stale": False}
        return {"available": False, "price": 0.0, "source": "Manual", "timestamp": None, "age_seconds": None, "session": session, "is_manual": True, "stale": True, "note": "Enter a manual current price."}

    candidates = []

    # Existing desktop websocket/BOATS overlay gets first priority when fresh.
    if live_quote:
        c = _candidate(live_quote.get("price"), live_quote.get("source", "Live quote"), live_quote.get("timestamp", datetime.now(NY)), session)
        if c:
            candidates.append(c)

    token = str(secrets.get("tiingo_token") or secrets.get("TIINGO_API_KEY") or secrets.get("TIINGO_API_TOKEN") or "").strip()

    # XAUUSD is routed completely outside Yahoo. V56 uses the free Dukascopy
    # public XAUUSD tick/candle feed as the primary source; no API key/login is
    # required. Twelve Data's XAU/USD demo route is only a free fallback.
    if xau_spot:
        # Prefer the persistent OANDA/Dukascopy live-stream row when it is fresh;
        # this avoids turning a 2-second dashboard refresh into a REST poll.
        if candidates:
            candidates.sort(key=lambda row: float(row.get("age_seconds", 1e9)))
            lc = candidates[0]
            if float(lc.get("age_seconds", 1e9)) <= 12.0:
                return {**lc, "available": True, "is_manual": False, "stale": False, "asset_type": "SPOT_METAL", "yahoo_used": False}
        direct = spot_gold_latest(secrets, cache_seconds=cache_seconds)
        c = _candidate(
            direct.get("price"), direct.get("source", "XAU/USD spot"),
            direct.get("timestamp", datetime.now(NY)), session,
            "Spot Gold routed without Yahoo. OANDA is preferred when configured; free Dukascopy/Twelve routes remain fallbacks.",
        )
        if c:
            # OANDA should be fresh within seconds; public fallback files can be
            # older around market closures and are labelled accordingly.
            _src = str(c.get("source", ""))
            _stale_after = 15.0 if "OANDA" in _src else 900.0
            stale=bool(float(c.get("age_seconds",1e9)) > _stale_after)
            return {**c, "available": True, "is_manual": False, "stale": stale, "asset_type": "SPOT_METAL", "yahoo_used": False}
        if mode == "Prefer live; manual fallback" and manual > 0:
            c = _candidate(manual, "Manual XAUUSD fallback", datetime.now(NY), session, "Non-Yahoo spot feed unavailable; using manual price.")
            return {**c, "available": True, "is_manual": True, "stale": False, "asset_type": "SPOT_METAL", "yahoo_used": False}
        close_row = latest_completed_close(ticker, secrets)
        if close_row.get("available") and float(close_row.get("price") or 0) > 0:
            c = _candidate(close_row.get("price"), close_row.get("source"), close_row.get("timestamp"), session, close_row.get("note", ""))
            return {**c, "available": True, "is_manual": False, "stale": True, "fallback_close": True, "asset_type": "SPOT_METAL", "yahoo_used": False}
        return {
            "available": False, "price": 0.0, "source": "XAU/USD spot unavailable", "timestamp": None,
            "age_seconds": None, "session": session, "is_manual": False, "stale": True,
            "asset_type": "SPOT_METAL", "yahoo_used": False,
            "note": "OANDA/Tiingo FX/Dukascopy/Twelve XAUUSD feeds are unavailable right now; enter a manual price if needed. Yahoo and GC=F are intentionally disabled for XAUUSD.",
        }

    # Crypto trades 24/7 and must never be gated by U.S. equity sessions.
    # Prefer the background Tiingo Crypto WebSocket quote when it is fresh, then
    # use Tiingo Crypto REST, with Yahoo/yfinance only as a fallback.
    if crypto_asset:
        candidates = [c for c in candidates if c and c.get("price", 0) > 0]
        candidates.sort(key=lambda c: float(c.get("age_seconds", 1e9)))
        if candidates and float(candidates[0].get("age_seconds", 1e9)) <= 30.0:
            return {**candidates[0], "available": True, "is_manual": False, "stale": False,
                    "asset_type": "CRYPTO", "yahoo_used": False, "market_hours": "24/7"}
        direct = None
        if token:
            try:
                crow = tiingo_crypto_latest(ticker, {"tiingo_token": token})
                if crow.get("available") and float(crow.get("price") or 0) > 0:
                    direct = (float(crow.get("price")), crow.get("timestamp"), str(crow.get("source") or "Tiingo Crypto"),
                              "24/7 Tiingo Crypto price; not restricted by stock market hours.")
            except Exception:
                direct = None
        if direct is None:
            yrow = _yahoo_snapshot_latest(ticker) or _yahoo_extended_latest(ticker)
            if yrow:
                direct = (*yrow, "Yahoo crypto fallback; crypto remains a 24/7 asset.")
        if direct:
            p, ts, source, note = direct
            c = _candidate(p, source, ts, session, note)
            if c:
                stale_after = 90.0 if "Tiingo" in str(source) else 900.0
                return {**c, "available": True, "is_manual": False,
                        "stale": bool(float(c.get("age_seconds", 1e9)) > stale_after),
                        "asset_type": "CRYPTO", "yahoo_used": ("Yahoo" in str(source) or "yfinance" in str(source)),
                        "market_hours": "24/7"}
        if mode == "Prefer live; manual fallback" and manual > 0:
            c = _candidate(manual, "Manual crypto fallback", datetime.now(NY), session, "Live crypto feed unavailable; using manual price.")
            return {**c, "available": True, "is_manual": True, "stale": False, "asset_type": "CRYPTO", "market_hours": "24/7"}
        close_row = latest_completed_close(ticker, secrets)
        if close_row.get("available") and float(close_row.get("price") or 0) > 0:
            c = _candidate(close_row.get("price"), close_row.get("source"), close_row.get("timestamp"), session, close_row.get("note", ""))
            return {**c, "available": True, "is_manual": False, "stale": True, "fallback_close": True,
                    "asset_type": "CRYPTO", "market_hours": "24/7", "yahoo_used": False}
        return {"available": False, "price": 0.0, "source": "Crypto feed unavailable", "timestamp": None,
                "age_seconds": None, "session": session, "is_manual": False, "stale": True,
                "asset_type": "CRYPTO", "yahoo_used": False, "market_hours": "24/7",
                "note": "Tiingo Crypto and Yahoo crypto fallbacks returned no usable price. Crypto is treated as 24/7, so this is a provider/symbol issue rather than a market-hours closure."}

    # Small shared cache for direct provider calls.
    cache = _load_cache()
    cached = cache.get(ticker, {})
    if cached and time.time() - float(cached.get("cached_epoch", 0) or 0) <= max(2, int(cache_seconds)):
        c = _candidate(cached.get("price"), cached.get("source"), cached.get("timestamp"), session, cached.get("note", ""))
        if c:
            candidates.append(c)
    else:
        direct = None
        # Prefer a configured full-tape/NBBO provider for U.S. stocks. This is
        # materially fresher and more reliable than Yahoo polling for live tools.
        if not yahoo_gold_futures and not crypto_asset and massive_configured(secrets):
            try:
                mrow = massive_stock_latest(ticker, secrets)
                if mrow.get("available") and float(mrow.get("price") or 0) > 0:
                    direct = (
                        float(mrow.get("price")), mrow.get("timestamp"),
                        str(mrow.get("source") or "Massive real-time SIP"),
                        "Massive real-time stock trade/NBBO feed.",
                    )
            except Exception:
                direct = None
        if direct is None:
            if session == "OVERNIGHT" and token:
                try:
                    p, ts, source = _tiingo_latest_overnight(ticker, {"tiingo_token": token})
                    if p and ts:
                        direct = (p, ts, source, "True BOATS overnight quote (entitlement required).")
                except Exception:
                    direct = None
            elif yahoo_gold_futures:
                # GC=F is intentionally Yahoo-native and trades far beyond US equity hours.
                # Do not gate its quote draw behind PRE/REGULAR/POST equity sessions.
                yrow = _yahoo_extended_latest(ticker) or _yahoo_snapshot_latest(ticker)
                if yrow:
                    direct = (*yrow, "Yahoo/yfinance COMEX gold-futures quote; distinct from XAUUSD spot.")
            elif session in ("PRE-MARKET", "REGULAR", "POST-MARKET"):
                if token:
                    trow = _tiingo_equity_latest(ticker, token)
                    if trow:
                        direct = (*trow, "Tiingo real-time/reference stock snapshot.")
                if direct is None:
                    yrow = _yahoo_extended_latest(ticker)
                    if yrow:
                        direct = (*yrow, "Best-effort Yahoo extended-hours quote; may be delayed.")

        if direct:
            p, ts, source, note = direct
            c = _candidate(p, source, ts, session, note)
            if c:
                candidates.append(c)
                cache[ticker] = {**c, "cached_epoch": time.time()}
                _save_cache(cache)

    # Choose freshest direct/live candidate. Session-aware staleness thresholds.
    candidates = [c for c in candidates if c and c.get("price", 0) > 0]
    candidates.sort(key=lambda c: float(c.get("age_seconds", 1e9)))
    chosen = candidates[0] if candidates else None
    stale_after = 180.0 if session in ("PRE-MARKET", "REGULAR", "POST-MARKET", "OVERNIGHT") else 3600.0
    if chosen:
        _src = str(chosen.get("source", ""))
        if "Massive" in _src:
            stale_after = 12.0
        elif "Tiingo" in _src and session in ("PRE-MARKET", "REGULAR", "POST-MARKET", "OVERNIGHT"):
            stale_after = 30.0

    if chosen and float(chosen.get("age_seconds", 1e9)) <= stale_after:
        _src = str(chosen.get("source", ""))
        _is_massive = "Massive" in _src
        return {**chosen, "available": True, "is_manual": False, "stale": False,
                "asset_type": "GOLD_FUTURES" if yahoo_gold_futures else ("US_EQUITY" if (_is_massive or "Tiingo" in _src) else "YAHOO_SYMBOL"),
                "yahoo_used": ("Yahoo" in _src or "yfinance" in _src)}

    if mode == "Prefer live; manual fallback" and manual > 0:
        reason = "Live/extended quote unavailable or stale; using your manual current price."
        c = _candidate(manual, "Manual fallback", datetime.now(NY), session, reason)
        return {**c, "available": True, "is_manual": True, "stale": False}

    # Universal final price safety net: when no current quote is usable, prefer
    # the most recent completed close over returning zero/unavailable. Manual
    # fallback above is intentionally preserved and still wins when supplied.
    close_row = latest_completed_close(ticker, secrets)
    if close_row.get("available") and float(close_row.get("price") or 0) > 0:
        c = _candidate(close_row.get("price"), close_row.get("source"), close_row.get("timestamp"), session, close_row.get("note", ""))
        return {**c, "available": True, "is_manual": False, "stale": True, "fallback_close": True,
                "asset_type": "GOLD_FUTURES" if yahoo_gold_futures else "YAHOO_SYMBOL",
                "yahoo_used": "Yahoo" in str(close_row.get("provider", "")) or "yfinance" in str(close_row.get("provider", ""))}

    if chosen:
        return {**chosen, "available": True, "is_manual": False, "stale": True, "note": (chosen.get("note", "") + " Quote is older than the active-session freshness threshold.").strip()}

    note = "No current active-session price or completed close available."
    if session == "OVERNIGHT" and not token:
        note += " True 8 PM-4 AM ET pricing requires an overnight data source such as Tiingo BOATS; enter a manual price instead."
    return {"available": False, "price": 0.0, "source": "Unavailable", "timestamp": None, "age_seconds": None, "session": session, "is_manual": False, "stale": True, "note": note}
