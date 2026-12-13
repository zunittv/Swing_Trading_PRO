"""15m-first cascade confluence. Research-only inferred stops and pressure.
All inputs are completed candles; adjustments are bounded, and never alter risk.
"""
import math
import pandas as pd
from .engine import candles, indicators

DEFAULT_WEIGHTS={'15m':0.50,'1h':0.10,'5m':0.20,'1m':0.20}

def normalize_weights(weights=None):
    w=dict(DEFAULT_WEIGHTS)
    if weights:
        for k,v in weights.items():
            if k in w and math.isfinite(float(v)) and float(v)>=0:w[k]=float(v)
    s=sum(w.values())
    if not s:raise ValueError('At least one positive weight required')
    return {k:v/s for k,v in w.items()}

def learn_weights(base=None, outcomes=None, cap=.05, minimum=30):
    """Outcomes: independent completed paper samples each with timeframe, R. No in-sample auto promotion."""
    weights=normalize_weights(base)
    outcomes=outcomes or []
    if len(outcomes)<minimum:return weights,{'eligible':False,'count':len(outcomes),'reason':'Insufficient independently validated completed demo trades'}
    grouped={k:[] for k in weights}
    for item in outcomes:
        k=item.get('timeframe'); r=item.get('R')
        if k in grouped and isinstance(r,(int,float)) and math.isfinite(r):grouped[k].append(max(-3,min(3,float(r))))
    multipliers={k:(1+max(-cap,min(cap,(sum(a)/len(a))*0.02))) if len(a)>=minimum else 1 for k,a in grouped.items()}
    adjusted=normalize_weights({k:v*multipliers[k] for k,v in weights.items()})
    return adjusted,{'eligible':True,'count':len(outcomes),'reason':'Research-only bounded weights; use separate forward testing before adopting'}

def _assessment(frame,tf):
    d=candles(frame,tf)
    if len(d)<40:return None
    i=indicators(d)
    latest=i.iloc[-1];previous=i.iloc[-2]
    atr=float(latest.atr) if pd.notna(latest.atr) else 0.0
    if not math.isfinite(atr) or atr<=0:return None
    hist=float(latest['hist']);delta=hist-float(previous['hist'])
    low=float(d.low.tail(20).min());high=float(d.high.tail(20).max())
    lowest_close=float(d.close.tail(20).min());highest_close=float(d.close.tail(20).max())
    close=float(latest.close)
    prior_support=float(d.low.iloc[-21:-1].min())
    prior_resistance=float(d.high.iloc[-21:-1].max())
    breakdown=close<prior_support;breakout=close>prior_resistance
    # Signed volume is only a candle-direction proxy, not aggressor buy/sell volume.
    window=d.tail(20)
    signed=window.volume.where(window.close>=window.open,-window.volume)
    recent=float(signed.tail(5).sum()); earlier=float(signed.iloc[-10:-5].sum())
    total=max(float(window.volume.tail(10).sum()),1e-9)
    pressure=(recent-earlier)/total
    long_score=(25 if hist>0 else 0)+(25 if delta>0 else 0)+(20 if pressure>0 else 0)+(15 if close>float(latest['mean']) else 0)+(15 if close<=low+0.35*max(high-low,1e-9) else 0)
    short_score=(25 if hist<0 else 0)+(25 if delta<0 else 0)+(20 if pressure<0 else 0)+(15 if close<float(latest['mean']) else 0)+(15 if close>=high-0.35*max(high-low,1e-9) else 0)
    # Reversal entry below support is candidate only, never observed stop locations.
    return {'timeframe':tf,'last_close':close,'low':low,'lowest_close':lowest_close,'high':high,'highest_close':highest_close,
            'previous_support':prior_support,'previous_resistance':prior_resistance,'support_breakdown':bool(breakdown),
            'resistance_breakout':bool(breakout),'macd_hist':hist,'macd_change':delta,'pressure_change':pressure,
            'atr':atr,'long_score':long_score,'short_score':short_score,
            'modeled_2r_long_incentive':round(low+2*atr,3),'modeled_2r_short_incentive':round(high-2*atr,3)}

def assess(frame,weights=None,stop_offsets=(3,6,15,30,50,60,90,100,150)):
    if not isinstance(frame.index,pd.DatetimeIndex):raise ValueError('Timestamp indexed candles required')
    w=normalize_weights(weights)
    parts={tf:_assessment(frame,tf) for tf in w}
    if not parts['15m']:
        return {'available':False,'reason':'Need at least 40 completed 15-minute candles (and ATR warm-up)','timeframes':parts,'weights':w}
    active={k:v for k,v in parts.items() if v is not None}
    weight_sum=sum(w[k] for k in active)
    long=round(sum(w[k]*v['long_score'] for k,v in active.items())/weight_sum,1)
    short=round(sum(w[k]*v['short_score'] for k,v in active.items())/weight_sum,1)
    leader=parts['15m']; pivot=leader['lowest_close']; bottom=leader['low']
    # Lowest close and breached support are observed; projected stops are hypotheses.
    reference=max(pivot,leader['previous_support'])
    levels=[{'offset_usd':float(x),'hypothetical_long_stop':round(reference-float(x),3)} for x in stop_offsets if float(x)>0]
    short_reference=min(leader['highest_close'],leader['previous_resistance'])
    short_levels=[{'offset_usd':float(x),'hypothetical_short_stop':round(short_reference+float(x),3)} for x in stop_offsets if float(x)>0]
    finest=next((tf for tf in ('1m','5m','15m','1h') if parts[tf] and frame.volume.sum()>0),None)
    buyer_weight=round(long,1);seller_weight=round(short,1)
    return {'available':True,'buyer_incentive_score':buyer_weight,'seller_incentive_score':seller_weight,'weights':w,'timeframes':parts,'long_score':long,'short_score':short,
            'fifteen_minute_lowest_close':pivot,'fifteen_minute_low':bottom,
            'fifteen_minute_support':leader['previous_support'],'support_breakdown':leader['support_breakdown'],
            'modeled_long_stops':levels,'modeled_short_stops':short_levels,
            'finest_volume_timeframe':finest,'volume_note':'Candle volume is activity proxy; GC trades are preferable for genuine traded volume.',
            'note':'These are modeled candidate levels and confluence scores, NOT actual stop inventories or estimated win rates.'}
