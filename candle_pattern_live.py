from __future__ import annotations

from datetime import datetime
from typing import Any
import numpy as np
import pandas as pd

from volume_rr_live import (
    NY, SUPPORTED_TIMEFRAMES, MAJOR_TIMEFRAMES,
    _download_1m, _download_1h, _download_1d, _frame_for_tf,
    _bar_end, _micro_volume_zone, _pivot_closes, _weighted_band, _proximity_score,
)


def _volume_split(row: pd.Series) -> tuple[float, float]:
    """Estimate directional participation while preserving both sides of every candle."""
    o,h,l,c = [float(row[k]) for k in ("Open","High","Low","Close")]
    v=max(float(row.get("Volume",0) or 0),0.0)
    span=max(h-l,1e-9)
    body=(c-o)/span
    close_location=((c-l)/span)-0.5
    buy_share=float(np.clip(0.50 + 0.22*body + 0.18*close_location,0.15,0.85))
    return v*buy_share, v*(1.0-buy_share)


def _recent_pivot_close(frame: pd.DataFrame, pos: int, kind: str, before_only: bool = True) -> tuple[float|None,str|None]:
    if pos <= 0:
        return None,None
    x=frame.iloc[:pos] if before_only else frame.iloc[:pos+1]
    x=x.tail(40)
    closes=x["Close"].astype(float).to_numpy()
    idxs=list(x.index)
    if len(closes)<2:
        return None,None
    candidates=[]
    for i in range(1,len(closes)-1):
        if kind=="LOW" and closes[i] <= closes[i-1] and closes[i] <= closes[i+1]:
            candidates.append((i,float(closes[i])))
        if kind=="HIGH" and closes[i] >= closes[i-1] and closes[i] >= closes[i+1]:
            candidates.append((i,float(closes[i])))
    if not candidates:
        i=int(np.argmin(closes) if kind=="LOW" else np.argmax(closes))
        return float(closes[i]),pd.Timestamp(idxs[i]).isoformat()
    i,val=candidates[-1]
    return val,pd.Timestamp(idxs[i]).isoformat()


def _major_risk(frame: pd.DataFrame, pos: int, side: str, manual: float=0.0) -> dict[str,Any]:
    if manual and float(manual)>0:
        return {"price":float(manual),"source":"MANUAL","timestamp":None}
    kind="LOW" if side=="BUYER" else "HIGH"
    value,ts=_recent_pivot_close(frame,pos,kind)
    if value is None:
        hist=frame.iloc[:pos].tail(20)
        if hist.empty:
            return {"price":None,"source":"UNAVAILABLE","timestamp":None}
        if side=="BUYER":
            j=hist["Close"].astype(float).idxmin()
        else:
            j=hist["Close"].astype(float).idxmax()
        value=float(hist.loc[j,"Close"]); ts=pd.Timestamp(j).isoformat()
    return {"price":float(value),"source":"AUTO PIVOT CLOSE","timestamp":ts}


def _minor_risk(frame: pd.DataFrame, pos: int, side: str, major: float|None) -> dict[str,Any]:
    """Latest opposing-color pullback close that improves risk without invalidating major structure."""
    if pos <= 0:
        return {"price":major,"source":"MAJOR FALLBACK","timestamp":None}
    hist=frame.iloc[max(0,pos-10):pos]
    rows=[]
    for ts,row in hist.iterrows():
        green=float(row["Close"])>=float(row["Open"])
        if side=="BUYER" and not green:
            p=float(row["Close"])
            if major is None or p>major:
                rows.append((ts,p))
        if side=="SELLER" and green:
            p=float(row["Close"])
            if major is None or p<major:
                rows.append((ts,p))
    if rows:
        ts,p=rows[-1]
        return {"price":p,"source":"LATEST OPPOSING-COLOR PULLBACK CLOSE","timestamp":pd.Timestamp(ts).isoformat()}
    return {"price":major,"source":"MAJOR FALLBACK","timestamp":None}


def _rr_lines(entry: float, buyer_risk: float|None, seller_risk: float|None) -> dict[str,Any]:
    out={}
    if buyer_risk is not None and entry>buyer_risk:
        risk=entry-buyer_risk
        out["buyer"]={"entry":entry,"risk":buyer_risk,"risk_distance":risk,"tp_2r":entry+2*risk}
    else:
        out["buyer"]=None
    if seller_risk is not None and seller_risk>entry:
        risk=seller_risk-entry
        out["seller"]={"entry":entry,"risk":seller_risk,"risk_distance":risk,"tp_2r":entry-2*risk}
    else:
        out["seller"]=None
    return out


def _thresholds(low_close: float|None, high_close: float|None) -> dict[str,float|None]:
    if low_close is None or high_close is None or high_close<=low_close:
        return {"long_2r_entry":None,"short_2r_entry":None}
    return {
        "long_2r_entry":(high_close+2*low_close)/3.0,
        "short_2r_entry":(2*high_close+low_close)/3.0,
    }


def _band_from_points(points:list[float],weights:list[float]) -> dict[str,float]|None:
    return _weighted_band(points,weights)


def analyze_pattern_timeframe(
    tf:str,
    frame:pd.DataFrame,
    one_minute:pd.DataFrame,
    current_price:float,
    bars:int=14,
    buyer_major_risk:float=0.0,
    seller_major_risk:float=0.0,
    logic_context:dict[str,Any]|None=None,
)->dict[str,Any]:
    if frame is None or frame.empty or len(frame)<6:
        return {"timeframe":tf,"available":False,"reason":"Not enough bars"}
    x=frame.tail(max(60,bars+25)).copy()
    cp=float(current_price or x["Close"].iloc[-1])
    avg_vol=max(float(x["Volume"].fillna(0).tail(20).mean()),1.0)
    median_range=max(float((x["High"]-x["Low"]).abs().tail(20).median()),abs(cp)*0.001,1e-6)

    buyer_major=_major_risk(x,len(x), "BUYER", buyer_major_risk)
    seller_major=_major_risk(x,len(x), "SELLER", seller_major_risk)
    buyer_minor=_minor_risk(x,len(x),"BUYER",buyer_major.get("price"))
    seller_minor=_minor_risk(x,len(x),"SELLER",seller_major.get("price"))

    high_close,low_close=_pivot_closes(x,len(x),cp)
    if high_close is None: high_close=float(x["Close"].tail(20).max())
    if low_close is None: low_close=float(x["Close"].tail(20).min())
    th=_thresholds(low_close,high_close)

    events=[]
    buyer_tps=[]; buyer_tp_w=[]
    seller_tps=[]; seller_tp_w=[]
    buyer_stops=[]; buyer_stop_w=[]
    seller_stops=[]; seller_stop_w=[]

    start=max(1,len(x)-bars)
    for pos in range(start,len(x)):
        row=x.iloc[pos]
        ts=pd.Timestamp(x.index[pos])
        end=_bar_end(ts,tf)
        buy_micro=_micro_volume_zone(one_minute,ts,end,"BUYER")
        sell_micro=_micro_volume_zone(one_minute,ts,end,"SELLER")
        buy_vol,sell_vol=_volume_split(row)
        buy_entry=float(buy_micro["entry"]) if buy_micro else float(row["Close"])
        sell_entry=float(sell_micro["entry"]) if sell_micro else float(row["Close"])

        # Historical risk state at this candle, preserving major + short-term pullback lines.
        bmaj=_major_risk(x,pos,"BUYER",buyer_major_risk)
        smaj=_major_risk(x,pos,"SELLER",seller_major_risk)
        bmin=_minor_risk(x,pos,"BUYER",bmaj.get("price"))
        smin=_minor_risk(x,pos,"SELLER",smaj.get("price"))
        b_risk=bmin.get("price") if bmin.get("price") is not None else bmaj.get("price")
        s_risk=smin.get("price") if smin.get("price") is not None else smaj.get("price")

        br=_rr_lines(buy_entry,b_risk,None).get("buyer")
        sr=_rr_lines(sell_entry,None,s_risk).get("seller")
        if br:
            buyer_tps.append(br["tp_2r"]); buyer_tp_w.append(max(buy_vol,1.0))
            buyer_stops.append(br["risk"]); buyer_stop_w.append(max(buy_vol,1.0))
        if sr:
            seller_tps.append(sr["tp_2r"]); seller_tp_w.append(max(sell_vol,1.0))
            seller_stops.append(sr["risk"]); seller_stop_w.append(max(sell_vol,1.0))

        events.append({
            "timestamp":ts.isoformat(),
            "color":"GREEN" if float(row["Close"])>=float(row["Open"]) else "RED",
            "close":float(row["Close"]),
            "volume":float(row.get("Volume",0) or 0),
            "buyer_volume_est":float(buy_vol),"seller_volume_est":float(sell_vol),
            "buyer_entry":buy_entry,"seller_entry":sell_entry,
            "buyer_major_risk":bmaj.get("price"),"buyer_minor_risk":bmin.get("price"),
            "seller_major_risk":smaj.get("price"),"seller_minor_risk":smin.get("price"),
            "buyer_tp_2r":None if not br else br["tp_2r"],
            "seller_tp_2r":None if not sr else sr["tp_2r"],
            "buyer_confirmation":"1m volume" if buy_micro else f"{tf} close fallback",
            "seller_confirmation":"1m volume" if sell_micro else f"{tf} close fallback",
            "buyer_micro_poc":None if not buy_micro else buy_micro.get("poc"),
            "seller_micro_poc":None if not sell_micro else sell_micro.get("poc"),
        })

    # Moving now-lines from current price using current major/minor risks.
    active_buyer_risk=buyer_minor.get("price") if buyer_minor.get("price") is not None else buyer_major.get("price")
    active_seller_risk=seller_minor.get("price") if seller_minor.get("price") is not None else seller_major.get("price")
    current_lines=_rr_lines(cp,active_buyer_risk,active_seller_risk)

    buyer_tp_band=_band_from_points(buyer_tps,buyer_tp_w)
    seller_tp_band=_band_from_points(seller_tps,seller_tp_w)
    buyer_stop_band=_band_from_points(buyer_stops,buyer_stop_w)
    seller_stop_band=_band_from_points(seller_stops,seller_stop_w)

    tolerance=max(median_range*(0.7 if tf in MAJOR_TIMEFRAMES else 0.45),abs(cp)*(0.005 if tf in MAJOR_TIMEFRAMES else 0.0025),1e-6)
    btp=buyer_tp_band.get("center") if buyer_tp_band else None
    stp=seller_tp_band.get("center") if seller_tp_band else None
    bst=buyer_stop_band.get("center") if buyer_stop_band else None
    sst=seller_stop_band.get("center") if seller_stop_band else None

    # Incentive switch zones: seller covers vs buyer stops/long entry, and buyer TPs vs seller stops/short entry.
    long_entry=th.get("long_2r_entry"); short_entry=th.get("short_2r_entry")
    down_points=[p for p in [stp,bst,long_entry] if p is not None]
    up_points=[p for p in [btp,sst,short_entry] if p is not None]
    downside_flip=float(np.mean(down_points)) if down_points else None
    upside_flip=float(np.mean(up_points)) if up_points else None

    last=x.iloc[-1]
    buy_now,sell_now=_volume_split(last)
    total_now=max(buy_now+sell_now,1.0)
    buy_pressure=buy_now/total_now*100
    sell_pressure=sell_now/total_now*100

    down_align=np.mean([
        _proximity_score(stp,bst,tolerance),
        _proximity_score(stp,long_entry,tolerance),
        _proximity_score(bst,long_entry,tolerance),
    ]) if stp is not None and bst is not None and long_entry is not None else 0.0
    up_align=np.mean([
        _proximity_score(btp,sst,tolerance),
        _proximity_score(btp,short_entry,tolerance),
        _proximity_score(sst,short_entry,tolerance),
    ]) if btp is not None and sst is not None and short_entry is not None else 0.0

    volume_multiple=float(last.get("Volume",0) or 0)/avg_vol
    volume_score=min(100.0,volume_multiple*50.0)
    base_score=0.42*max(down_align,up_align)+0.38*volume_score+0.20*max(buy_pressure,sell_pressure)

    ctx=logic_context or {}
    adjustments=[]
    logic_bonus=0.0
    if ctx.get("macd_bias") in {"BULLISH","BEARISH"}:
        same=(ctx["macd_bias"]=="BULLISH" and down_align>=up_align) or (ctx["macd_bias"]=="BEARISH" and up_align>down_align)
        logic_bonus += 7.0 if same else -3.0
        adjustments.append(f"MACD {ctx['macd_bias']}")
    if ctx.get("gex_regime"):
        reg=str(ctx["gex_regime"]).upper()
        if "NEGATIVE" in reg:
            logic_bonus+=5.0; adjustments.append("Negative GEX amplifies moves")
        elif "POSITIVE" in reg:
            logic_bonus-=2.0; adjustments.append("Positive GEX may damp moves")

    # Optional Volume Pressure confirmation. This is intentionally a small overlay:
    # candle/2R/volume remains the primary pattern logic, and the pressure result is
    # only passed in for the same timeframe by app.py.
    pressure_bias=str(ctx.get("volume_pressure_bias") or "").upper()
    pressure_score=float(ctx.get("volume_pressure_score",0) or 0)
    demand_strength=float(ctx.get("demand_strength",0) or 0)
    supply_strength=float(ctx.get("supply_strength",0) or 0)
    zone_balance=float(ctx.get("pressure_zone_balance",demand_strength-supply_strength) or 0)
    if pressure_bias in {"LONG","SHORT"}:
        pressure_agrees = (pressure_bias=="LONG" and buy_pressure>=sell_pressure) or (pressure_bias=="SHORT" and sell_pressure>=buy_pressure)
        pressure_bonus=min(6.0,abs(pressure_score)*0.06)
        logic_bonus += pressure_bonus if pressure_agrees else -min(3.0,pressure_bonus*0.5)
        adjustments.append(f"Volume Pressure {pressure_bias} {pressure_score:+.0f}")
    if abs(zone_balance)>=12:
        zone_agrees=(zone_balance>0 and buy_pressure>=sell_pressure) or (zone_balance<0 and sell_pressure>=buy_pressure)
        zone_bonus=min(4.0,abs(zone_balance)*0.08)
        logic_bonus += zone_bonus if zone_agrees else -min(2.0,zone_bonus*0.5)
        adjustments.append(f"Pressure zones {zone_balance:+.0f}")

    score=float(np.clip(base_score+logic_bonus,0,100))

    if down_align>=65 and buy_pressure>=50:
        prediction="BUY INCENTIVE / REVERSAL PRESSURE"
    elif up_align>=65 and sell_pressure>=50:
        prediction="SELL INCENTIVE / REVERSAL-DOWN PRESSURE"
    elif sell_pressure>buy_pressure+10:
        prediction="SELLER CONTROL / CONTINUATION RISK"
    elif buy_pressure>sell_pressure+10:
        prediction="BUYER CONTROL / CONTINUATION POTENTIAL"
    else:
        prediction="BALANCED / WAIT FOR 2R CONVERGENCE"

    return {
        "timeframe":tf,"group":"MAJOR" if tf in MAJOR_TIMEFRAMES else "MINOR","available":True,
        "current_price":cp,"recent_high_close":float(high_close),"recent_low_close":float(low_close),
        "buyer_major_risk":buyer_major,"buyer_minor_risk":buyer_minor,
        "seller_major_risk":seller_major,"seller_minor_risk":seller_minor,
        "current_buyer":current_lines.get("buyer"),"current_seller":current_lines.get("seller"),
        "long_2r_entry":long_entry,"short_2r_entry":short_entry,
        "buyer_tp_band":buyer_tp_band,"seller_tp_band":seller_tp_band,
        "buyer_stop_band":buyer_stop_band,"seller_stop_band":seller_stop_band,
        "downside_incentive_change":downside_flip,"upside_incentive_change":upside_flip,
        "downside_alignment":float(down_align),"upside_alignment":float(up_align),
        "buyer_pressure_pct":float(buy_pressure),"seller_pressure_pct":float(sell_pressure),
        "volume_multiple":float(volume_multiple),"volume_score":float(volume_score),
        "pattern_score":score,"prediction":prediction,
        "logic_adjustments":adjustments,
        "pressure_zone_context": {
            "bias": pressure_bias or None,
            "pressure_score": pressure_score,
            "demand_strength": demand_strength,
            "supply_strength": supply_strength,
            "zone_balance": zone_balance,
        } if any(k in ctx for k in ("volume_pressure_bias","demand_strength","supply_strength","pressure_zone_balance")) else None,
        "events":events[-bars:],
        "tolerance":float(tolerance),
    }


def _summary(rows:list[dict[str,Any]])->dict[str,Any]:
    valid=[r for r in rows if r.get("available")]
    if not valid:
        return {"score":0.0,"signal":"NO DATA","major_score":0.0,"minor_score":0.0}
    def grp(name):
        xs=[r for r in valid if r.get("group")==name]
        if not xs:return 0.0
        w=np.array([max(r.get("volume_score",1),1) for r in xs],float)
        return float(np.average([r.get("pattern_score",0) for r in xs],weights=w))
    major=grp("MAJOR"); minor=grp("MINOR")
    vals=[x for x in [major if major else None,minor if minor else None] if x is not None]
    score=float(np.mean(vals)) if vals else 0.0
    if major>=70 and minor>=70:
        sig="MAJOR + MINOR CANDLE INCENTIVES ALIGNING"
    elif score>=70:
        sig="SELECTED CANDLE INCENTIVES ALIGNING"
    elif score>=55:
        sig="CANDLE INCENTIVES BUILDING"
    else:
        sig="NO STRONG CANDLE INCENTIVE ALIGNMENT"
    return {"score":score,"signal":sig,"major_score":major,"minor_score":minor}


def analyze_live_candle_pattern(
    ticker:str,
    timeframes:list[str]|None=None,
    current_price:float|None=None,
    bars:int=14,
    manual_risk_lines:dict[str,dict[str,float]]|None=None,
    logic_context_by_tf:dict[str,dict[str,Any]]|None=None,
)->dict[str,Any]:
    ticker=str(ticker or "").upper().strip()
    if not ticker: raise ValueError("Ticker is required.")
    tfs=[tf for tf in (timeframes or SUPPORTED_TIMEFRAMES) if tf in SUPPORTED_TIMEFRAMES]
    if not tfs: raise ValueError("Choose at least one timeframe.")
    bars=max(4,min(30,int(bars)))
    one=_download_1m(ticker)
    hour=_download_1h(ticker) if any(tf in {"1h","4h"} for tf in tfs) else pd.DataFrame()
    day=_download_1d(ticker) if "1D" in tfs else pd.DataFrame()
    source=next((df for df in [one,hour,day] if df is not None and not df.empty),None)
    if source is None: raise RuntimeError(f"{ticker}: no market bars returned.")
    cp=float(current_price) if current_price and float(current_price)>0 else float(source["Close"].iloc[-1])

    rows=[]
    risks=manual_risk_lines or {}
    ctxs=logic_context_by_tf or {}
    for tf in tfs:
        frame=_frame_for_tf(tf,one,hour,day)
        r=risks.get(tf,{}) or {}
        try:
            rows.append(analyze_pattern_timeframe(
                tf,frame,one,cp,bars,
                buyer_major_risk=float(r.get("buyer",0) or 0),
                seller_major_risk=float(r.get("seller",0) or 0),
                logic_context=ctxs.get(tf,{}) or {},
            ))
        except Exception as exc:
            rows.append({"timeframe":tf,"group":"MAJOR" if tf in MAJOR_TIMEFRAMES else "MINOR","available":False,"reason":str(exc)})
    sm=_summary(rows)
    return {
        "ticker":ticker,"current_price":cp,"timeframes":rows,"selected_timeframes":tfs,
        "pattern_alignment_score":sm["score"],"pattern_signal":sm["signal"],
        "major_score":sm["major_score"],"minor_score":sm["minor_score"],
        "bars":bars,"analyzed_at":datetime.now(NY).isoformat(timespec="seconds"),
        "method_note":(
            "Every candle retains estimated buyer AND seller participation. Directional volume is inferred from candle body/close location and is not true aggressor-side tape. "
            "Major buyer/seller risk uses manual overrides when supplied; otherwise recent pivot closes. Minor risk is the latest opposing-color pullback close that improves the major risk. "
            "For every live or historical entry, the moving 2R line is calculated directly from entry and risk. 1m matching-color volume refines entries inside higher-timeframe candles when available."
        ),
    }


def build_pattern_plan(result:dict[str,Any], plan_timeframes:list[str]|None=None)->dict[str,Any]:
    rows=[r for r in result.get("timeframes",[]) if r.get("available")]
    if plan_timeframes:
        allowed=set(plan_timeframes)
        rows=[r for r in rows if r.get("timeframe") in allowed]
    if not rows:
        return {"available":False,"reason":"No selected timeframe has usable pattern data."}

    weights=np.array([max(float(r.get("volume_score",0)),10.0)*(1.35 if r.get("group")=="MAJOR" else 1.0) for r in rows],float)
    long_votes=[]; short_votes=[]
    for r in rows:
        pred=str(r.get("prediction",""))
        long_score=float(r.get("downside_alignment",0))*0.55 + float(r.get("buyer_pressure_pct",50))*0.45
        short_score=float(r.get("upside_alignment",0))*0.55 + float(r.get("seller_pressure_pct",50))*0.45
        if "BUY" in pred: long_score+=8
        if "SELL" in pred: short_score+=8
        long_votes.append(long_score); short_votes.append(short_score)
    long_score=float(np.average(long_votes,weights=weights))
    short_score=float(np.average(short_votes,weights=weights))
    if long_score >= short_score+5:
        direction="LONG"
    elif short_score >= long_score+5:
        direction="SHORT"
    else:
        direction="WAIT"

    cp=float(result.get("current_price",0))
    if direction=="LONG":
        risks=[float((r.get("buyer_minor_risk") or {}).get("price") or (r.get("buyer_major_risk") or {}).get("price") or 0) for r in rows]
        risks=[x for x in risks if 0<x<cp]
        stop=max(risks) if risks else None
        target=cp+2*(cp-stop) if stop is not None else None
    elif direction=="SHORT":
        risks=[float((r.get("seller_minor_risk") or {}).get("price") or (r.get("seller_major_risk") or {}).get("price") or 0) for r in rows]
        risks=[x for x in risks if x>cp]
        stop=min(risks) if risks else None
        target=cp-2*(stop-cp) if stop is not None else None
    else:
        stop=target=None

    strongest=sorted(rows,key=lambda r:float(r.get("pattern_score",0)),reverse=True)
    return {
        "available":True,"direction":direction,"entry":cp,"stop":stop,"target_2r":target,
        "long_score":float(long_score),"short_score":float(short_score),
        "timeframes":[r.get("timeframe") for r in rows],
        "strongest_timeframes":[r.get("timeframe") for r in strongest[:3]],
        "notes":[
            f"{r.get('timeframe')}: {r.get('prediction')} · score {float(r.get('pattern_score',0)):.0f}/100"
            for r in strongest[:5]
        ],
    }
