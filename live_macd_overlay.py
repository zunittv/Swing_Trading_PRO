from __future__ import annotations

from collections import deque
from datetime import datetime
from pathlib import Path
from threading import RLock, Thread
from time import sleep, time
from typing import Any
from zoneinfo import ZoneInfo
import csv
import json
import math
import re

import numpy as np
import pandas as pd
import market_data as yf
from market_data import is_spot_gold, is_yahoo_gold_futures, normalize_symbol, provider_symbol, spot_gold_latest, spot_gold_provider_status

NY = ZoneInfo("America/New_York")
BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
TICK_DIR = DATA / "live_macd_ticks"
TICK_DIR.mkdir(parents=True, exist_ok=True)

ALL_TIMEFRAMES = ["5s","10s","30s","1m","2m","3m","5m","10m","15m","30m","1h","4h","1D"]
SUBMINUTE_TIMEFRAMES = {"5s":5,"10s":10,"30s":30}
MINUTE_RULES = {"2m":"2min","3m":"3min","5m":"5min","10m":"10min","15m":"15min","30m":"30min"}

_STREAMS: dict[str, dict[str, Any]] = {}
_STREAM_LOCK = RLock()
_FRAME_CACHE: dict[str, tuple[float, pd.DataFrame]] = {}
_FRAME_LOCK = RLock()


def _canonical_ticker(ticker: str) -> str:
    raw = str(ticker or "").upper().strip()
    return normalize_symbol(raw) if is_spot_gold(raw) else raw


def _safe_symbol(ticker: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.=-]+", "_", _canonical_ticker(ticker))


def _source_label(ticker: str, timeframe: str) -> str:
    if is_spot_gold(ticker):
        if timeframe in SUBMINUTE_TIMEFRAMES:
            return "Live XAUUSD · OANDA / Tiingo FX / Dukascopy fallback"
        if timeframe in {"1m", "1h", "1D"}:
            return "XAUUSD routed candles · OANDA / Dukascopy / Tiingo FX fallback"
        return "XAUUSD routed candles · OANDA / Dukascopy / Tiingo FX · locally resampled"
    if timeframe in SUBMINUTE_TIMEFRAMES:
        return "Yahoo Finance polled futures quote" if is_yahoo_gold_futures(ticker) else "Tiingo IEX reference stream"
    if timeframe in {"1m", "1h", "1D"}:
        return "Yahoo Finance / yfinance" if is_yahoo_gold_futures(ticker) else "Yahoo market history"
    return "Yahoo market history · locally resampled"


def _tick_path(ticker: str, day: str | None = None) -> Path:
    day = day or datetime.now(NY).strftime("%Y%m%d")
    return TICK_DIR / f"{_safe_symbol(ticker)}_{day}.csv"


def _append_tick_disk(ticker: str, ts: pd.Timestamp, price: float) -> None:
    path = _tick_path(ticker, ts.tz_convert(NY).strftime("%Y%m%d"))
    new = not path.exists()
    try:
        with path.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if new:
                w.writerow(["timestamp","price"])
            w.writerow([ts.isoformat(), f"{float(price):.8f}"])
    except Exception:
        pass


def _load_today_ticks(ticker: str, max_rows: int = 60000) -> pd.DataFrame:
    path = _tick_path(ticker)
    if not path.exists():
        return pd.DataFrame(columns=["price"])
    try:
        x = pd.read_csv(path)
        if x.empty or "timestamp" not in x or "price" not in x:
            return pd.DataFrame(columns=["price"])
        x = x.tail(max_rows)
        idx = pd.to_datetime(x["timestamp"], utc=True, errors="coerce")
        out = pd.DataFrame({"price": pd.to_numeric(x["price"], errors="coerce").to_numpy()}, index=idx)
        out = out.dropna()
        if out.index.tz is None:
            out.index = out.index.tz_localize("UTC")
        return out.tz_convert(NY)
    except Exception:
        return pd.DataFrame(columns=["price"])


def _record_tick(ticker: str, timestamp: Any, price: Any) -> None:
    try:
        p = float(price)
        if not math.isfinite(p) or p <= 0:
            return
        ts = pd.Timestamp(timestamp)
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        ts = ts.tz_convert(NY)
    except Exception:
        return

    key = _canonical_ticker(ticker)
    with _STREAM_LOCK:
        state = _STREAMS.setdefault(key, {})
        q = state.setdefault("ticks", deque(maxlen=60000))
        q.append((ts, p))
        state["last_price"] = p
        state["last_timestamp"] = ts.isoformat()
        state["updates"] = int(state.get("updates", 0)) + 1
        state["status"] = "CONNECTED"
    _append_tick_disk(key, ts, p)


def _stream_worker(ticker: str, token: str) -> None:
    key = ticker.upper().strip()
    try:
        from websocket import create_connection
    except Exception as exc:
        with _STREAM_LOCK:
            _STREAMS.setdefault(key, {}).update({
                "status":"UNAVAILABLE",
                "error":f"websocket-client is not installed: {exc}",
                "running":False,
            })
        return

    styles = ["current","legacy"]
    while True:
        with _STREAM_LOCK:
            if not _STREAMS.get(key, {}).get("running", False):
                return
        connected = False
        last_error = ""
        for style in styles:
            ws = None
            try:
                with _STREAM_LOCK:
                    _STREAMS[key]["status"] = "CONNECTING"
                    _STREAMS[key]["error"] = ""
                xau_fx = is_spot_gold(key)
                ws = create_connection("wss://api.tiingo.com/fx" if xau_fx else "wss://api.tiingo.com/iex", timeout=20)
                stream_symbol = provider_symbol(key, "tiingo") if xau_fx else key.lower()
                threshold = 5 if xau_fx else 6
                if style == "current":
                    subscribe = {
                        "eventName":"subscribe",
                        "authorization":token,
                        "eventData":{"thresholdLevel":threshold,"tickers":[stream_symbol]},
                    }
                else:
                    subscribe = {
                        "eventName":"subscribe",
                        "eventData":{"authToken":token,"thresholdLevel":threshold,"tickers":[stream_symbol]},
                    }
                ws.send(json.dumps(subscribe))
                connected = True
                with _STREAM_LOCK:
                    _STREAMS[key]["status"] = "CONNECTED"
                    _STREAMS[key]["subscription_style"] = style

                while True:
                    with _STREAM_LOCK:
                        if not _STREAMS.get(key, {}).get("running", False):
                            try: ws.close()
                            except Exception: pass
                            return
                    raw = ws.recv()
                    if not raw:
                        continue
                    try:
                        msg = json.loads(raw)
                    except Exception:
                        continue

                    mtype = str(msg.get("messageType",""))
                    if mtype == "E":
                        last_error = str(msg)
                        raise RuntimeError(last_error)
                    if mtype != "A":
                        continue
                    data = msg.get("data")
                    if xau_fx and isinstance(data, list) and len(data) >= 8 and data[0] == "Q":
                        # Tiingo FX documented TOP layout:
                        # [Q, ticker, date, bidSize, bidPrice, midPrice, askSize, askPrice]
                        if data[5]:
                            _record_tick(key, data[2], data[5])
                    # Equity threshold reference-price payload: [timestamp, ticker, referencePrice]
                    elif isinstance(data, list) and len(data) >= 3 and not (isinstance(data[0], str) and data[0] in ("T","Q","B")):
                        _record_tick(key, data[0], data[2])
                    # Defensive support for full equity trade/quote payloads.
                    elif isinstance(data, list) and len(data) >= 8:
                        event = data[0]
                        if event in ("T","B") and len(data) > 9 and data[9]:
                            _record_tick(key, data[1], data[9])
                        elif event == "Q":
                            mid = data[6] if len(data) > 7 else None
                            if mid:
                                _record_tick(key, data[1], mid)
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                with _STREAM_LOCK:
                    _STREAMS.setdefault(key, {}).update({"status":"RECONNECTING","error":last_error})
                try:
                    if ws: ws.close()
                except Exception:
                    pass
                if connected:
                    break
                continue

        with _STREAM_LOCK:
            if not _STREAMS.get(key, {}).get("running", False):
                return
        sleep(3.0)


def _twelve_stream_worker(ticker: str, api_key: str) -> None:
    key=ticker.upper().strip()
    try:
        from websocket import create_connection
    except Exception as exc:
        with _STREAM_LOCK:
            _STREAMS.setdefault(key, {}).update({
                "status":"UNAVAILABLE","error":f"websocket-client is not installed: {exc}","running":False,
            })
        return

    while True:
        with _STREAM_LOCK:
            if not _STREAMS.get(key, {}).get("running", False):
                return
        ws=None
        try:
            url=f"wss://ws.twelvedata.com/v1/quotes/price?apikey={api_key}"
            with _STREAM_LOCK:
                _STREAMS[key]["status"]="CONNECTING"
                _STREAMS[key]["provider"]="Twelve Data XAU/USD WebSocket"
                _STREAMS[key]["error"]=""
            ws=create_connection(url,timeout=20)
            ws.send(json.dumps({"action":"subscribe","params":{"symbols":"XAU/USD"}}))
            with _STREAM_LOCK:
                _STREAMS[key]["status"]="CONNECTED"
            while True:
                with _STREAM_LOCK:
                    if not _STREAMS.get(key, {}).get("running", False):
                        try: ws.close()
                        except Exception: pass
                        return
                raw=ws.recv()
                if not raw: continue
                try: msg=json.loads(raw)
                except Exception: continue
                event=str(msg.get("event") or msg.get("type") or "").lower()
                if event=="price" or ("price" in msg and "timestamp" in msg):
                    price=msg.get("price")
                    ts=msg.get("timestamp")
                    if ts is not None:
                        try:
                            # Twelve Data documents UNIX timestamps on price events.
                            ts=pd.to_datetime(float(ts),unit="s",utc=True)
                        except Exception:
                            pass
                    _record_tick(key,ts or pd.Timestamp.now(tz="UTC"),price)
        except Exception as exc:
            with _STREAM_LOCK:
                _STREAMS.setdefault(key, {}).update({"status":"RECONNECTING","error":f"{type(exc).__name__}: {exc}"})
            try:
                if ws: ws.close()
            except Exception: pass
            sleep(3.0)


def _dukascopy_spot_worker(ticker: str) -> None:
    """Fallback XAUUSD collector using the shared spot_gold_latest router.

    The router may return OANDA, Tiingo FX, Dukascopy, or Twelve Data. The
    dedicated Tiingo FX websocket is preferred below when OANDA is absent and a
    Tiingo token is available.
    """
    key=str(ticker or "XAUUSD").upper().strip() or "XAUUSD"
    last_seen=None
    while True:
        with _STREAM_LOCK:
            if not _STREAMS.get(key, {}).get("running", False):
                return
            _STREAMS[key]["status"]="CONNECTING" if not _STREAMS[key].get("updates") else "CONNECTED"
            _STREAMS[key]["provider"]="XAUUSD routed polling"
        try:
            row=spot_gold_latest({},cache_seconds=4)
            price=float(row.get("price") or 0)
            if price>0:
                provider_ts=row.get("timestamp") or pd.Timestamp.now(tz="UTC")
                signature=(str(provider_ts),round(price,8))
                if signature != last_seen:
                    _record_tick(key,provider_ts,price)
                    last_seen=signature
                with _STREAM_LOCK:
                    _STREAMS[key]["status"]="CONNECTED"
                    _STREAMS[key]["provider"]="XAUUSD routed polling"
                    _STREAMS[key]["error"]=""
            else:
                with _STREAM_LOCK:
                    _STREAMS[key]["status"]="WAITING"
                    _STREAMS[key]["error"]="XAUUSD live quote not available yet."
        except Exception as exc:
            with _STREAM_LOCK:
                _STREAMS[key]["status"]="RECONNECTING"
                _STREAMS[key]["error"]=f"{type(exc).__name__}: {exc}"
        sleep(5.0)


def _yahoo_polled_price(ticker: str) -> tuple[float, pd.Timestamp] | None:
    """Observed Yahoo quote for futures sub-minute collection; no synthetic ticks."""
    try:
        t = yf.Ticker(ticker)
        fi = getattr(t, "fast_info", {}) or {}
        price = fi.get("last_price") or fi.get("lastPrice")
        if price and float(price) > 0:
            return float(price), pd.Timestamp.now(tz=NY)
    except Exception:
        pass
    try:
        frame = yf.download(ticker, period="1d", interval="1m", prepost=True, auto_adjust=True, progress=False, threads=False)
        frame = _flat(frame, ticker)
        if not frame.empty:
            return float(frame["Close"].iloc[-1]), pd.Timestamp(frame.index[-1])
    except Exception:
        pass
    return None


def _yahoo_futures_worker(ticker: str) -> None:
    key = _canonical_ticker(ticker)
    last_seen = None
    while True:
        try:
            row = _yahoo_polled_price(key)
            if row:
                price, ts = row
                signature = (round(float(price), 8), pd.Timestamp(ts).floor("s").isoformat())
                if signature != last_seen:
                    _record_tick(key, ts, price)
                    last_seen = signature
                with _STREAM_LOCK:
                    _STREAMS[key]["status"] = "CONNECTED"
                    _STREAMS[key]["provider"] = "Yahoo Finance polled futures quote"
                    _STREAMS[key]["error"] = ""
            else:
                with _STREAM_LOCK:
                    _STREAMS[key]["status"] = "WAITING"
                    _STREAMS[key]["error"] = "Yahoo futures quote not available yet."
        except Exception as exc:
            with _STREAM_LOCK:
                _STREAMS[key]["status"] = "RECONNECTING"
                _STREAMS[key]["error"] = f"{type(exc).__name__}: {exc}"
        sleep(5.0)


def ensure_tiingo_stream(ticker: str, token: str) -> dict[str, Any]:
    ticker = _canonical_ticker(ticker)
    token = str(token or "").strip()
    if not ticker:
        return {"status":"UNAVAILABLE","error":"Ticker required."}
    xau=is_spot_gold(ticker)
    yahoo_futures=is_yahoo_gold_futures(ticker)
    if not token and not xau and not yahoo_futures:
        return {"status":"NO TOKEN","error":"Tiingo token is required for 5s/10s/30s live reference-price bars on equities. GC=F uses Yahoo polling instead."}

    with _STREAM_LOCK:
        state = _STREAMS.get(ticker)
        if state and state.get("running") and state.get("thread") and state["thread"].is_alive():
            return stream_status(ticker)

        initial = _load_today_ticks(ticker)
        q = deque(maxlen=60000)
        for ts, row in initial.iterrows():
            q.append((pd.Timestamp(ts), float(row["price"])))

        state = {
            "running":True,
            "status":"STARTING",
            "error":"",
            "ticks":q,
            "updates":len(q),
            "started_at":datetime.now(NY).isoformat(timespec="seconds"),
        }
        if xau:
            _xau_status = spot_gold_provider_status({"tiingo_token": token} if token else {})
            if token and not bool(_xau_status.get("premium_provider_active")):
                # Tiingo FX top-of-book is a true push stream and is preferred to
                # polling when OANDA is not the active XAUUSD provider.
                thread = Thread(target=_stream_worker, args=(ticker, token), daemon=True, name=f"tiingo-fx-macd-{ticker}")
                state["provider"]="Tiingo FX XAUUSD WebSocket"
            else:
                thread = Thread(target=_dukascopy_spot_worker, args=(ticker,), daemon=True, name=f"xau-router-macd-{ticker}")
                state["provider"]=str(_xau_status.get("live_provider") or "XAUUSD routed polling")
        elif yahoo_futures:
            thread = Thread(target=_yahoo_futures_worker, args=(ticker,), daemon=True, name=f"yahoo-futures-macd-{_safe_symbol(ticker)}")
            state["provider"]="Yahoo Finance polled futures quote"
        else:
            thread = Thread(target=_stream_worker, args=(ticker, token), daemon=True, name=f"tiingo-macd-{ticker}")
            state["provider"]="Tiingo IEX"
        state["thread"] = thread
        _STREAMS[ticker] = state
        thread.start()
    return stream_status(ticker)


def stream_status(ticker: str) -> dict[str, Any]:
    key = _canonical_ticker(ticker)
    with _STREAM_LOCK:
        state = dict(_STREAMS.get(key, {}) or {})
    state.pop("ticks", None)
    state.pop("thread", None)
    state["ticker"] = key
    return state


def get_ticks(ticker: str) -> pd.DataFrame:
    key = _canonical_ticker(ticker)
    memory = []
    with _STREAM_LOCK:
        state = _STREAMS.get(key, {})
        q = state.get("ticks")
        if q:
            memory = list(q)
    if memory:
        idx = pd.DatetimeIndex([x[0] for x in memory])
        out = pd.DataFrame({"price":[x[1] for x in memory]}, index=idx)
        return out[~out.index.duplicated(keep="last")].sort_index()
    return _load_today_ticks(key)


def _flat(df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    x = df.copy()
    if isinstance(x.columns, pd.MultiIndex):
        # yfinance can return either (field,ticker) or (ticker,field).
        if ticker in x.columns.get_level_values(-1):
            try: x = x.xs(ticker, axis=1, level=-1, drop_level=True)
            except Exception: pass
        elif ticker in x.columns.get_level_values(0):
            try: x = x.xs(ticker, axis=1, level=0, drop_level=True)
            except Exception: pass
        if isinstance(x.columns, pd.MultiIndex):
            x.columns = [c[0] if isinstance(c, tuple) else c for c in x.columns]
    wanted = [c for c in ["Open","High","Low","Close","Volume"] if c in x.columns]
    x = x[wanted].copy()
    for c in wanted:
        x[c] = pd.to_numeric(x[c], errors="coerce")
    x = x.dropna(subset=["Close"])
    idx = pd.DatetimeIndex(x.index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    x.index = idx.tz_convert(NY)
    return x.sort_index()


def _cached_download(key: str, ttl: int, loader) -> pd.DataFrame:
    now = time()
    with _FRAME_LOCK:
        row = _FRAME_CACHE.get(key)
        if row and now - row[0] <= ttl:
            return row[1].copy()
    frame = loader()
    with _FRAME_LOCK:
        _FRAME_CACHE[key] = (now, frame.copy())
    return frame


def _download_1m(ticker: str) -> pd.DataFrame:
    key=f"1m:{ticker}"
    def load():
        try:
            return _flat(yf.download(ticker, period="7d", interval="1m", auto_adjust=True, progress=False, threads=False, prepost=True), ticker)
        except Exception:
            return pd.DataFrame()
    return _cached_download(key, 45, load)


def _download_1h(ticker: str) -> pd.DataFrame:
    key=f"1h:{ticker}"
    def load():
        try:
            return _flat(yf.download(ticker, period="3mo", interval="1h", auto_adjust=True, progress=False, threads=False, prepost=True), ticker)
        except Exception:
            return pd.DataFrame()
    return _cached_download(key, 180, load)


def _download_1d(ticker: str) -> pd.DataFrame:
    key=f"1d:{ticker}"
    def load():
        try:
            return _flat(yf.download(ticker, period="2y", interval="1d", auto_adjust=True, progress=False, threads=False, prepost=False), ticker)
        except Exception:
            return pd.DataFrame()
    return _cached_download(key, 600, load)


def _resample(frame: pd.DataFrame, rule: str, offset: str | None = "4h") -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    kwargs: dict[str, Any] = {"origin":"start_day"}
    if offset:
        kwargs["offset"] = offset
    out = frame.resample(rule, **kwargs).agg({
        "Open":"first","High":"max","Low":"min","Close":"last",
        **({"Volume":"sum"} if "Volume" in frame.columns else {})
    })
    return out.dropna(subset=["Close"])


def _ticks_to_bars(ticks: pd.DataFrame, seconds: int) -> pd.DataFrame:
    if ticks is None or ticks.empty:
        return pd.DataFrame()
    s = ticks["price"].astype(float)
    rule=f"{int(seconds)}s"
    o=s.resample(rule).first()
    h=s.resample(rule).max()
    l=s.resample(rule).min()
    c=s.resample(rule).last()
    out=pd.DataFrame({"Open":o,"High":h,"Low":l,"Close":c})
    out["Volume"]=0.0
    return out.dropna(subset=["Close"])


def _inject_live_price(frame: pd.DataFrame, price: float | None) -> pd.DataFrame:
    if frame is None or frame.empty or not price or float(price)<=0:
        return frame
    x=frame.copy()
    p=float(price)
    idx=x.index[-1]
    x.loc[idx,"Close"]=p
    if "High" in x.columns:
        x.loc[idx,"High"]=max(float(x.loc[idx,"High"]),p)
    if "Low" in x.columns:
        x.loc[idx,"Low"]=min(float(x.loc[idx,"Low"]),p)
    return x


def _atr(frame: pd.DataFrame, length: int=14) -> pd.Series:
    high=frame["High"].astype(float)
    low=frame["Low"].astype(float)
    close=frame["Close"].astype(float)
    prev=close.shift(1)
    tr=pd.concat([high-low,(high-prev).abs(),(low-prev).abs()],axis=1).max(axis=1)
    return tr.ewm(alpha=1/length,adjust=False).mean()


def _macd_components(frame: pd.DataFrame, basis: str="ATR normalized", fast: int=12, slow: int=26, signal_len: int=9) -> pd.DataFrame:
    if frame is None or frame.empty:
        return pd.DataFrame()
    x=frame.dropna(subset=["Close"]).copy()
    if len(x) < slow+signal_len+2:
        return pd.DataFrame()
    close=x["Close"].astype(float)
    ef=close.ewm(span=fast,adjust=False).mean()
    es=close.ewm(span=slow,adjust=False).mean()
    macd=ef-es
    signal=macd.ewm(span=signal_len,adjust=False).mean()
    hist=macd-signal
    if basis=="Raw":
        mb,sb,hb=macd,signal,hist
    elif basis=="% of price":
        denom=close.replace(0,np.nan)
        mb=macd/denom*100
        sb=signal/denom*100
        hb=hist/denom*100
    else:
        atr=_atr(x,14).replace(0,np.nan)
        mb=macd/atr
        sb=signal/atr
        hb=hist/atr
    return pd.DataFrame({"MACD":mb,"Signal":sb,"Histogram":hb},index=x.index).replace([np.inf,-np.inf],np.nan).dropna()


def _latest_live_price(ticker: str, ticks: pd.DataFrame, one_minute: pd.DataFrame) -> float | None:
    if ticks is not None and not ticks.empty:
        try:return float(ticks["price"].iloc[-1])
        except Exception:pass
    if one_minute is not None and not one_minute.empty:
        try:return float(one_minute["Close"].iloc[-1])
        except Exception:pass
    return None


def _build_frames(ticker: str, selected: list[str], ticks: pd.DataFrame) -> dict[str,pd.DataFrame]:
    need_minute=any(tf in selected for tf in ["1m","2m","3m","5m","10m","15m","30m"])
    need_hour=any(tf in selected for tf in ["1h","4h"])
    need_day="1D" in selected
    one=_download_1m(ticker) if need_minute else pd.DataFrame()
    hour=_download_1h(ticker) if need_hour else pd.DataFrame()
    day=_download_1d(ticker) if need_day else pd.DataFrame()
    live_price=_latest_live_price(ticker,ticks,one)
    if not one.empty: one=_inject_live_price(one,live_price)
    if not hour.empty: hour=_inject_live_price(hour,live_price)
    if not day.empty: day=_inject_live_price(day,live_price)

    frames: dict[str,pd.DataFrame]={}
    for tf in selected:
        if tf in SUBMINUTE_TIMEFRAMES:
            frames[tf]=_ticks_to_bars(ticks,SUBMINUTE_TIMEFRAMES[tf])
        elif tf=="1m":
            frames[tf]=one
        elif tf in MINUTE_RULES:
            frames[tf]=_resample(one,MINUTE_RULES[tf],"4h")
        elif tf=="1h":
            frames[tf]=hour
        elif tf=="4h":
            frames[tf]=_resample(hour,"4h","4h")
        elif tf=="1D":
            frames[tf]=day
    return frames


def analyze_live_macd_overlay(
    ticker: str,
    timeframes: list[str] | None=None,
    basis: str="ATR normalized",
    points: int=80,
    token: str="",
    start_stream: bool=True,
    fast: int=12,
    slow: int=26,
    signal_len: int=9,
) -> dict[str,Any]:
    ticker=_canonical_ticker(ticker)
    if not ticker:
        raise ValueError("Ticker is required.")
    selected=[tf for tf in (timeframes or ALL_TIMEFRAMES) if tf in ALL_TIMEFRAMES]
    if not selected:
        raise ValueError("Choose at least one timeframe.")
    points=max(25,min(200,int(points)))
    basis=basis if basis in ("ATR normalized","% of price","Raw") else "ATR normalized"
    fast=max(2,min(100,int(fast)))
    slow=max(fast+1,min(200,int(slow)))
    signal_len=max(2,min(100,int(signal_len)))

    wants_sub=any(tf in SUBMINUTE_TIMEFRAMES for tf in selected)
    stream={"status":"NOT NEEDED"}
    if wants_sub:
        stream=ensure_tiingo_stream(ticker,token) if start_stream else stream_status(ticker)

    ticks=get_ticks(ticker)
    frames=_build_frames(ticker,selected,ticks)

    overlay=pd.DataFrame(index=range(-points+1,1),dtype=float)
    statuses=[]
    for tf in selected:
        frame=frames.get(tf,pd.DataFrame())
        comp=_macd_components(frame,basis=basis,fast=fast,slow=slow,signal_len=signal_len)
        required=slow+signal_len+2
        if comp.empty:
            bars=int(len(frame)) if frame is not None else 0
            statuses.append({
                "timeframe":tf,"available":False,"bars":bars,"needed":required,
                "progress_pct":min(100.0,bars/required*100.0) if required else 0.0,
                "source":_source_label(ticker, tf),
                "note":"Warming up" if bars else "No bars",
            })
            continue
        values=comp["MACD"].tail(points).astype(float).to_numpy()
        series=pd.Series(values,index=range(-len(values)+1,1))
        overlay[tf]=series.reindex(overlay.index)
        last=comp.iloc[-1]
        prev=comp.iloc[-2] if len(comp)>=2 else last
        statuses.append({
            "timeframe":tf,"available":True,"bars":int(len(frame)),"needed":required,"progress_pct":100.0,
            "macd":float(last["MACD"]),"signal":float(last["Signal"]),"hist":float(last["Histogram"]),
            "direction":"RISING" if float(last["MACD"])>float(prev["MACD"]) else "FALLING" if float(last["MACD"])<float(prev["MACD"]) else "FLAT",
            "timestamp":pd.Timestamp(comp.index[-1]).isoformat(),
            "source":_source_label(ticker, tf),
        })

    overlay["Zero"]=0.0
    # Convert NaNs to None for API/JSON consumers while keeping a simple records format.
    chart_rows=[]
    for bar_ago,row in overlay.iterrows():
        item={"bars_ago":int(bar_ago)}
        for col,val in row.items():
            item[col]=None if pd.isna(val) else float(val)
        chart_rows.append(item)

    latest_price=_latest_live_price(ticker,ticks,_download_1m(ticker))
    return {
        "ticker":ticker,"basis":basis,"selected_timeframes":selected,
        "fast":fast,"slow":slow,"signal_length":signal_len,
        "latest_price":latest_price,
        "stream":stream_status(ticker) if wants_sub else stream,
        "tick_count":int(len(ticks)),"chart_rows":chart_rows,"statuses":statuses,
        "points":points,"analyzed_at":datetime.now(NY).isoformat(timespec="seconds"),
        "note":(
            "Each line is the MACD line for one timeframe, aligned by bars-to-now so differently sized timeframes can share one chart. "
            + (
                "For XAUUSD, 5s/10s/30s are built only from newly observed Dukascopy public ticks; they are never fabricated from 1-minute candles. "
                "Native Dukascopy 1m/1h/Daily candles feed the historical lines, with the other selected timeframes resampled locally. Yahoo and GC=F are not used."
                if is_spot_gold(ticker) else
                "5s/10s/30s are built only from real Tiingo IEX reference-price updates collected by the app; they are never backfilled from 1m candles. "
                "2m/3m/5m/10m/15m/30m are resampled from Yahoo 1m bars, and 4h is resampled from 1h bars."
            )
        ),
    }
