"""Closed-bar multiframe conversion and fall-off research proxy.
Not a reconstruction of real stop orders, dealer positioning, or executions.
"""
import math
import pandas as pd
from .engine import candles, indicators


def ladder(df: pd.DataFrame, timeframes=('1m','2m','5m','10m','15m','30m','1h','4h')):
    results=[]
    for tf in timeframes:
        d=candles(df,tf)
        if len(d)<25: continue
        i=indicators(d)
        sample=i.tail(min(len(i),70))
        v=sample.volume.clip(lower=0).astype(float)
        # Open-anchored signed candle volume is only a *proxy* for trapped inventory.
        signed=v.where(sample.close>=sample.open,-v)
        if float(v.sum())<=0: continue
        lookback=sample.tail(12)
        recent=signed.tail(12)
        earlier=signed.iloc[-24:-12]
        recent_pressure=float(recent.sum()/max(v.tail(12).sum(),1e-9))
        earlier_pressure=float(earlier.sum()/max(v.iloc[-24:-12].sum(),1e-9)) if len(earlier) else 0
        falloff=max(0,abs(earlier_pressure)-abs(recent_pressure)) if recent_pressure*earlier_pressure>=0 else 0
        high=float(lookback.high.max());low=float(lookback.low.min());price=float(sample.close.iloc[-1]);width=max(high-low,1e-9)
        location=(price-low)/width
        # Bottom-of-range conversion is *potential*, requires positive pressure change and MACD hist recovery.
        bottom=(location<=.33 and recent_pressure>earlier_pressure and i['hist'].iloc[-1]>i['hist'].iloc[-2])
        top=(location>=.67 and recent_pressure<earlier_pressure and i['hist'].iloc[-1]<i['hist'].iloc[-2])
        bias='BOTTOM_REVERSAL_CANDIDATE' if bottom else 'TOP_REVERSAL_CANDIDATE' if top else 'FALLOFF' if falloff>.15 else 'NEUTRAL'
        results.append({'timeframe':tf,'group':'major' if tf in ('15m','30m','1h','4h') else 'minor',
          'price':round(price,3),'range_low':round(low,3),'range_high':round(high,3),'range_location_pct':round(location*100,1),
          'early_pressure':round(earlier_pressure,3),'latest_pressure':round(recent_pressure,3),
          'stack_falloff':round(falloff,3),'bottom_conversion':bool(bottom),'top_conversion':bool(top),'interpretation':bias})
    return results


def align(rows):
    major=[r for r in rows if r['group']=='major'];minor=[r for r in rows if r['group']=='minor']
    def tally(rs,key):return sum(r[key] for r in rs)
    major_bottom=tally(major,'bottom_conversion'); minor_bottom=tally(minor,'bottom_conversion')
    major_top=tally(major,'top_conversion'); minor_top=tally(minor,'top_conversion')
    # Require a major confirmation; minor-only setups are watch signals.
    if major_bottom and minor_bottom and not major_top:return {'signal':'LONG_CANDIDATE','reason':'Major and minor bottom-conversion proxies align'}
    if major_top and minor_top and not major_bottom:return {'signal':'SHORT_CANDIDATE','reason':'Major and minor top-conversion proxies align'}
    return {'signal':'WAIT','reason':'No unambiguous major/minor conversion alignment'}
