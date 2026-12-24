"""Stateless mobile API. Only cache public market data. Forecasts live on the device."""
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import threading
import time

import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse

from . import history as h, model as m, occ
from .macro import get_macro_calendar
from chart_research import analyze_chart_bars
from compact_context import (analyze_seasonal_timing, holiday_timing, infer_dealer_hedge_curve,
                             infer_options_positioning)
from gex_engine import analyze_naive_gex
from hosted_desk import primitives
from market_data import Ticker
from mtf_confluence import build_alignment, selected_zones
from timeframe_engine import _score_frame, ALIGNMENT_WEIGHTS

router = APIRouter(prefix="/api/opening")
SYMBOL = Query(min_length=1, max_length=9, pattern=r"^[A-Z]{1,7}(-[A-Z])?$")
gate = threading.BoundedSemaphore(2)
pool = ThreadPoolExecutor(max_workers=5)
lock = threading.Lock()
cache, pending = {}, {}


def cached(key, ttl, fn):
    """Coalesce slow remote requests and cap both queued work and stored results."""
    with lock:
        if key in cache and cache[key][0] > time.monotonic():
            return cache[key][1]
        if key in pending:
            return pending[key]
        if len(pending) >= 10:
            raise HTTPException(503, "Data providers are busy. Retry in a moment.")

        def task():
            try:
                result = fn()
                if key[0] == "chain" and not result.get("available"):
                    return result
                with lock:
                    if len(cache) >= 22:
                        cache.pop(next(iter(cache)))
                    cache[key] = (time.monotonic()+ttl, future)
                return result
            finally:
                with lock:
                    pending.pop(key, None)
        future = pending[key] = pool.submit(task)
        return future


def candles(symbol):
    try:
        return cached(("bars", symbol), 45, lambda: h.fetch(symbol)).result(timeout=35)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(503, "Stock history unavailable. Saved opens are still on this device.") from exc


def context(symbol, days, ref, chain):
    # Reuse the validated stock feed. A preview may only use completed sessions.
    end = date.fromisoformat(ref["day"])
    rows = [(h.bell(d)+timedelta(minutes=5*i), *bar) for d in sorted(days) if d <= end
            for i, bar in sorted(days[d].items()) if i >= 0]
    bars = pd.DataFrame(rows, columns=["t","open","high","low","close","volume"]).set_index("t")
    tech, contexts, risks = [], {}, []
    for tf, minutes in (("5m",5), ("15m",15), ("30m",30), ("1h",60)):
        frame = bars.resample(f"{minutes}min", origin="start_day", offset="30min").agg(
            dict(open="first", high="max", low="min", close="last", volume="sum")).dropna().tail(480)
        try:
            contexts[tf] = analyze_chart_bars(frame, symbol, tf)
            r = asdict(_score_frame(frame.rename(columns=str.title), tf, "Regular session"))
            tech.append(r)
            p = r["price"]
            buffer = .45*max(r["atr"], p*.0025)
            for side, stop in (("long", min(p-buffer, r["support20"])),
                               ("short", max(p+buffer, r["resistance20"]))):
                risks.append({"Timeframe": tf+" "+side, "Stop risk": stop, "2R": 3*p-2*stop})
        except (ValueError, IndexError, KeyError, RuntimeError, ZeroDivisionError):
            continue
    align = (sum(r["score"]*ALIGNMENT_WEIGHTS.get(r["timeframe"],1) for r in tech)*100/12 /
             sum(ALIGNMENT_WEIGHTS.get(r["timeframe"],1) for r in tech)) if tech else 50
    price = ref["close"]
    aligned = build_alignment(contexts, price, price*.0015, bars.index[-1])
    zones = [dict(price=z["price"], effect=z.get("effect",""), weight=z.get("weight",1),
                  kinds=z.get("kinds", []), sources=[str(i) for i in z.get("sources", [])])
             for z in selected_zones(aligned, minimum=2, limit=20)]
    return dict(ticker=symbol, price=price, gex=chain, chart_rows=bars.tail(180).to_dict("records"),
                risk_rows=risks, risk={"atr": contexts.get("15m",{}).get("atr")},
                clusters=zones, mtf={"alignment_score": align, "timeframes": tech},
                volume_pressure=aligned["valid"], _open_capture=h.now_et().isoformat())


def can_save(plan, now, target):
    prev = h.adjacent(target)
    stamps = [plan["snapshot"]]
    if plan["name"] in (m.VERIFIED,occ.NAME):
        stamps.append(plan["details"]["source"])
    return (plan["reference"]["day"] == prev.isoformat() and now < h.bell(target)
            and all(h.close_time(prev) <= datetime.fromisoformat(stamp) <= now for stamp in stamps))


def build_maps(symbol, rr, side, unwind, span, dte, iv):
    days, splits = candles(symbol)
    now = h.now_et()
    target = h.next_open(now)
    ref = h.prior(days, target)
    preview = not ref
    if preview and h.trading(now.date()) and now >= h.bell(now.date()):
        ref = h.prior(days, now.date())
    if not ref:
        raise HTTPException(503, "Waiting for the prior close and at least five complete US stock openings.")
    try:
        chain = cached(("chain",symbol,ref["day"]), 300, lambda: analyze_naive_gex(
            symbol, {"opening_map":True}, spot_override=ref["close"], spot_source="Regular close")
            ).result(timeout=12)
    except Exception:
        chain = {}
    if not any(r[0]>=target.isoformat() for r in chain.get("opening_chain",[])):
        try:
            report = cached(("occ",symbol,ref["day"]),600,lambda:occ.series(symbol)).result(timeout=12)
            chain = occ.make_chain(symbol,report,days,splits,target,ref)
        except (ValueError, OSError, TimeoutError, HTTPException):
            chain = {}
    a = context(symbol, days, ref, chain)
    stats = h.study(days, splits, now.date() if preview else target)
    plans, issues = [], {}
    for name in (m.VERIFIED, m.INFERRED):
        try:
            curve = {}
            if name == m.INFERRED:
                curve = infer_dealer_hedge_curve(a, infer_options_positioning(a, {}, None),
                                                dte_days=dte, base_iv_pct=iv)
            plan = m.build(a, curve, name, target, ref, stats, rr, list(m.SIDES)[side], unwind, span)
            if name == m.VERIFIED and chain.get("occ"):
                plan["name"] = occ.NAME
                plan["details"].update(chain["occ"])
            plan["windows"] = [m.best_windows(plan, i) for i in range(len(h.LABELS))]
            plan["distances"] = h.distances(ref["scale"])
            # Deduplicate unchanged results despite a later refresh timestamp.
            fingerprint = {**plan, "snapshot":None, "details":{**plan["details"],"source":None}}
            plan["id"] = sha256(json.dumps(fingerprint, separators=(",",":"), sort_keys=True,
                                            allow_nan=False).encode()).hexdigest()
            plans.append(plan)
        except (ValueError, ArithmeticError, KeyError, TypeError):
            issues[name] = ("No usable listed options for this opening. Retry later for the verified chain."
                            if name == m.VERIFIED else "Insufficient inferred levels for this stock.")
    if not plans:
        raise HTTPException(503, "No opening map available for these inputs. Try another stock or refresh later.")
    now = h.now_et()
    for p in plans:
        p["eligible"] = can_save(p, now, target)
    return JSONResponse(dict(plans=plans, issues=issues, labels=h.LABELS, now=now.isoformat(),
                             bell=h.bell(target).isoformat(), preview=preview,
                             coverage=primitives(aligned_rows(a))))


def aligned_rows(a):
    return [[r["timeframe"], r["score"], r["rsi14"], r["atr"],
             a["volume_pressure"].get(r["timeframe"],{}).get("pressure_score")]
            for r in a["mtf"]["timeframes"]]


@router.get("/maps")
def maps(symbol:str=SYMBOL, rr:float=Query(2,ge=.5,le=10), side:int=Query(0,ge=0,le=3),
         unwind:int=Query(10,ge=0,le=100), span:int=Query(10,ge=5,le=40),
         dte:int=Query(21,ge=1,le=180), iv:float=Query(35,ge=1,le=500)):
    if not gate.acquire(timeout=1):
        raise HTTPException(503, "Other maps are calculating. Try again in a few seconds.")
    try:
        return build_maps(symbol,rr,side,unwind,span,dte,iv)
    finally:
        gate.release()


@router.get("/sessions")
def sessions(symbol:str=SYMBOL):
    days, splits = candles(symbol)
    now = h.now_et()
    result = {}
    for d, slots in days.items():
        if h.bell(d) > now:
            continue
        daily = slots.get(-1) or {}
        result[d.isoformat()] = dict(bars=h.first_half(slots), conflict=daily.get("conflict"),
                                     open=daily.get("open"), split=any(x>=d for x in splits))
    return dict(symbol=symbol, sessions=result, now=now.isoformat())


def _extract(article: dict) -> dict:
    # yfinance news shape has changed over time; support both flat and nested content.
    content = article.get("content") if isinstance(article.get("content"), dict) else article
    title = str(content.get("title") or article.get("title") or "")
    provider = content.get("provider") or article.get("publisher") or ""
    if isinstance(provider, dict):
        provider = provider.get("displayName") or provider.get("name") or ""
    pub = (
        content.get("pubDate")
        or content.get("displayTime")
        or article.get("providerPublishTime")
        or article.get("pubDate")
    )
    ts = None
    try:
        if isinstance(pub, (int, float)):
            ts = datetime.fromtimestamp(float(pub), tz=timezone.utc).astimezone(h.ET)
        elif pub:
            p = pd.Timestamp(pub)
            if p.tzinfo is None:
                p = p.tz_localize("UTC")
            ts = p.tz_convert(h.ET).to_pydatetime()
    except Exception:
        ts = None

    url = ""
    canonical = content.get("canonicalUrl") if isinstance(content, dict) else None
    if isinstance(canonical, dict):
        url = str(canonical.get("url") or "")
    elif canonical:
        url = str(canonical)
    return {"title": title, "provider": str(provider), "published": ts, "url": url}


def news(symbol):
    items = []
    seen = set()
    for original in Ticker(symbol).news or []:
        row = _extract(original)
        title = row["title"].strip()
        if not title or title in seen or not row["published"]:
            continue
        seen.add(title)
        items.append([row["published"].isoformat(),title,row["provider"],row["url"]])
    return sorted(items, reverse=True)[:16]


def earnings(symbol):
    window = (Ticker(symbol).calendar or {}).get("Earnings Date", [])
    return sorted({str(d)[:10] for d in window if str(d)[:10]>=h.now_et().date().isoformat()})


@router.get("/timing")
def timing(symbol:str=SYMBOL):
    now = h.now_et()
    jobs = {
        "news": (symbol, lambda:news(symbol)),
        "earnings": (symbol, lambda:earnings(symbol)),
        "macro": ("US", lambda:get_macro_calendar().get("events", [])),
        "months": (symbol, lambda:analyze_seasonal_timing(symbol,now).get("monthly_profile", []))
    }
    futures = {key:cached((key,s,now.date()),600,fn) for key,(s,fn) in jobs.items()}
    wait(futures.values(),timeout=12)
    result = {k:f.result() if f.done() and not f.exception() else [] for k,f in futures.items()}
    result["holiday"] = holiday_timing(now)
    result["now"] = now.isoformat()
    return primitives(result)
