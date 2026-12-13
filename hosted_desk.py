"""Read-only hosted desk. Only public bars and book snapshots enter shared caches."""
import math
import time
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
import market_data
from gold_playbook_bridge import engine
from multi_play_planner import clean_bars, build_plays
from chart_research import analyze_chart_bars
from mtf_confluence import build_alignment, selected_zones, scenario_paths, conversion_confluence, stage_confluence
from timeframe_engine import _score_frame, ALIGNMENT_WEIGHTS
from strategy_scores import preset_comparison, build_entry_choices
import perp_books as hl

router = APIRouter(prefix="/api")
CACHE, LOCK = {}, threading.Lock()
LIMITS = [threading.Lock() for _ in range(19)]
BOOKS = ThreadPoolExecutor(max_workers=6)
SLOTS = threading.BoundedSemaphore(2)


def remember(key, ttl, fn):
    with LIMITS[hash(key) % len(LIMITS)]:
        with LOCK:
            row = CACHE.get(key)
            if row and row[0] > time.monotonic():
                return row[1]
        value = fn()
        with LOCK:
            if len(CACHE) >= 96:
                CACHE.pop(next(iter(CACHE)))
            CACHE[key] = (time.monotonic() + ttl, value)
        return value


def primitives(v):
    if isinstance(v, dict):
        return {str(k): primitives(val) for k, val in v.items()}
    if isinstance(v, (list, tuple)):
        return [primitives(i) for i in v]
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, datetime):
        return v.isoformat()
    return v


class Research(BaseModel):
    ticker: str = Field(min_length=1, max_length=58)
    entries: list[int] = Field(default_factory=lambda:[15,30,50,70], min_length=1, max_length=6)
    capture: int = Field(90, ge=5, le=125)
    buffer: float = Field(0.5, ge=0, le=3)
    rr: float = Field(1.5, ge=0.5, le=10)


def chart_rows(frame):
    return [[int(t.timestamp()), round(o,8), round(h,8), round(l,8), round(c,8), round(v,2)]
            for t,o,h,l,c,v in frame.tail(180).itertuples(name=None)]


def make_snapshot(symbol, raw, params, *, demo=False):
    bars = clean_bars(raw)
    # The router supplies 1m opening timestamps. Label the chart with the observed minute.
    asof = bars.index[-1]
    plans = build_plays(bars, entry_locations=sorted(set(params.entries)), target_capture=params.capture,
                        min_rr=params.rr, stop_atr_buffer=params.buffer, risk_usd=50)
    price = plans['price']
    contexts, frames, tech = {}, {}, []
    for tf in ('1m','2m','5m','10m','15m','30m','1h','4h'):
        f = bars if tf=='1m' else engine.candles(bars,tf)
        f = f.loc[f.index<=asof]
        if tf in ('1m','5m','15m','30m','1h'):
            frames[tf] = chart_rows(f)
        contexts[tf] = analyze_chart_bars(f, symbol, tf)
        try:
            tech.append(asdict(_score_frame(f.rename(columns=str.title),tf,'Same snapshot')))
        except (ValueError, RuntimeError, IndexError, KeyError, ZeroDivisionError):
            pass
    aligned = build_alignment(contexts, price, price*.0015, asof)
    zones = [{k:v for k,v in z.items() if k not in ('per_tf','evidence')}
             for z in selected_zones(aligned, minimum=2, limit=8)]
    paths, _ = scenario_paths(aligned, price, stages=4)
    align = (sum(r['score'] * ALIGNMENT_WEIGHTS.get(r['timeframe'],1) for r in tech)
             /sum(ALIGNMENT_WEIGHTS.get(r['timeframe'],1) for r in tech)*100/12) if tech else None
    scores = preset_comparison(dict(ticker=symbol,mtf={'alignment_score':align,'timeframes':tech},
                                     volume_pressure=aligned['valid']),{})
    # Structural scenarios use only observed stack zones in this same time window.
    extra = build_entry_choices(dict(price=price, risk={'atr':plans['atr_15m']},clusters=zones),50,params.rr) if zones else []
    for row in extra:
        row['id']='ZONE-'+row['id']
        row['style']='Zone · '+row['style']
    plays = []
    for play in plans['plays'] + extra:
        entry, stop, target = (play[key] for key in ('entry', 'stop', 'target'))
        if min(entry, stop, target) <= 0:
            continue
        if ((play['direction'] == 'LONG' and stop < entry < target) or
                (play['direction'] == 'SHORT' and target < entry < stop)):
            plays.append(play)
    if not plays:
        raise ValueError("No usable levels")
    for row in plays:
        for k in ('units','planned_loss','risk_usd'):
            row.pop(k,None)
    ladder = {v['timeframe']:v for v in plans['ladder']}
    for row in aligned['coverage']:
        tf = row['timeframe']
        info = plans['cascade']['timeframes'].get(tf) or {}
        row.update(long=info.get('long_score'),short=info.get('short_score'),
                   signal=ladder.get(tf,{}).get('interpretation'))
    return primitives(dict(ticker=symbol, demo=demo, frames=frames, asof=asof.isoformat(),
        source='Synthetic preview' if demo else str(raw.attrs.get('data_source') or 'Market data router'),
        price=price, low=plans['range_low'], high=plans['range_high'], atr=plans['atr_15m'],
        long=plans['cascade'].get('long_score'),short=plans['cascade'].get('short_score'),
        alignment=plans['alignment'],plays=plays,zones=zones,coverage=aligned['coverage'],
        stages=stage_confluence(paths,aligned['tolerance'])[:18],
        conversions=conversion_confluence(paths,aligned['tolerance'])[:12],strategies=scores))


def contract_name(ticker):
    """Resolve the explicit HL: prefix without changing the underlying spot ticker."""
    name = ticker[3:].upper()
    if not re.fullmatch(r'[A-Z0-9._:-]{1,55}', name):
        raise HTTPException(422, "Choose a Hyperliquid perpetual from Perps.")
    fixed = {coin.upper(): coin for coin in hl.REFERENCES.values()}
    if name in fixed:
        return fixed[name]
    matches = [coin for coin in directory() if coin.upper() == name]
    if len(matches) != 1:
        raise HTTPException(422, "This contract is unavailable. Check the Perps directory.")
    return matches[0]


def contract_bars(coin):
    end = int(time.time() // 60) * 60000
    start = end - 2880 * 60000
    payload = hl._info({"type":"candleSnapshot", "req":{
        "coin":coin, "interval":"1m", "startTime":start, "endTime":end - 1}})
    rows = []
    for row in payload:
        if row["s"] != coin or row["i"] != "1m":
            raise ValueError("Unexpected contract or interval")
        ts = int(row["t"])
        if start <= ts < end and ts % 60000 == 0 and int(row["T"]) < end:
            rows.append((ts, *(float(row[k]) for k in ("o","h","l","c","v"))))
    bars = pd.DataFrame(rows, columns=["time","open","high","low","close","volume"])
    bars.index = pd.to_datetime(bars.pop("time"), unit="ms", utc=True)
    bars.attrs["data_source"] = f"Hyperliquid · {coin} perpetual · contract trades"
    return bars


def history(symbol):
    if symbol.startswith("HL:"):
        coin = contract_name(symbol)
        try:
            return remember(("hl-1m",coin), 30, lambda:contract_bars(coin))
        except Exception:
            raise HTTPException(503, "Perpetual candle history is unavailable. Try again shortly.")
    return remember(('1m',symbol),35,lambda:market_data.download(symbol,period='5d',interval='1m',
                                                                progress=False,auto_adjust=False))


@router.post('/desk')
def desk(params:Research):
    name = params.ticker.strip().upper()
    if not name.startswith("HL:"):
        name = market_data.normalize_symbol(name)
    if (not name.startswith("HL:") and not re.fullmatch(r'[A-Z0-9^][A-Z0-9.^=_-]{0,23}',name)) or name=='DEMO':
        raise HTTPException(422,"Choose one market ticker.")
    if any(n<5 or n>95 for n in params.entries):
        raise HTTPException(422,"Use entry percentages from 5 to 95.")
    if not SLOTS.acquire(timeout=2):
        raise HTTPException(503,'Analysis is busy. Please try again shortly.')
    try:
        raw=history(name)
        try:
            clean_bars(raw)
        except (ValueError,TypeError):
            if name == "XAUUSD":
                raise HTTPException(503,"Spot gold minute history is unavailable. Retry later or open the separate gold perpetual.")
            if name.startswith("HL:"):
                raise HTTPException(503,"Too few perpetual trades for a chart.")
            raise HTTPException(503,"No usable minute history. Try Data Health or another ticker.")
        return make_snapshot(name,raw,params)
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(503,"Check the feed. Range plans need at least 40 fifteen-minute candles with a usable price range.")
    except Exception:
        raise HTTPException(503,"Historical analysis is unavailable for this ticker. Try Data Health.")
    finally:
        SLOTS.release()


def directory():
    try:
        return remember('directory',600,lambda:hl.listing(hl._info({'type':'allPerpMetas'})))
    except Exception:
        raise HTTPException(503,"Market list unavailable. Saved pins can still be checked.")


@router.get('/perps/markets')
def markets():
    return {'markets':directory(),'references':hl.REFERENCES}


@router.get('/perps')
def perps(coins:str=''):
    names=list(dict.fromkeys(coins.split(',')))
    if len(names)>5 or not all(re.fullmatch(r'[A-Za-z0-9._:-]{1,55}',n) for n in names):
        raise HTTPException(422,"Choose up to five perpetual markets.")
    if set(names)-set(hl.REFERENCES.values()) and set(names)-set(directory()):
        raise HTTPException(422,"Refresh the active market list.")
    jobs={n:BOOKS.submit(remember,('perp',n),3,lambda c=n:hl._read(c)) for n in names}
    books={k:f.result() for k,f in jobs.items()}
    now=time.time()
    for key,row in books.items():
        if 'error' not in row and not -5<=now-row['timestamp']<=20:
            books[key]={'error':'Stale feed'}
    return {'books':books,'serverTime':now}
