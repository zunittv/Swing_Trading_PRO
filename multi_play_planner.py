"""Selectable multi-play trade ideas. Research only, never sends orders."""
from __future__ import annotations
import math
import pandas as pd
from gold_playbook_bridge import engine, weighted_cascade, stacks


def clean_bars(raw):
    """Normalize provider bars without substituting futures volume for spot volume."""
    if raw is None or raw.empty: raise ValueError('No historical price candles returned')
    df=raw.copy()
    if isinstance(df.columns, pd.MultiIndex):
        # yfinance variants: (Price, Ticker) or (Ticker, Price)
        df.columns=[next((str(a) for a in col if str(a).lower() in ('open','high','low','close','volume')),str(col[0])) for col in df.columns]
    df.columns=[str(c).lower().strip() for c in df.columns]
    df=df.loc[:,~df.columns.duplicated()]
    if not isinstance(df.index,pd.DatetimeIndex):
        for name in ('timestamp','datetime','date'):
            if name in df:
                df=df.set_index(name);break
    if not isinstance(df.index,pd.DatetimeIndex):raise ValueError('Timestamp-indexed candles required')
    df.index=pd.to_datetime(df.index,utc=True)
    for name in ('open','high','low','close'):
        if name not in df:raise ValueError('Missing '+name+' in feed')
        df[name]=pd.to_numeric(df[name],errors='coerce')
    if 'volume' not in df:df['volume']=0.0
    df['volume']=pd.to_numeric(df['volume'],errors='coerce').fillna(0).clip(lower=0)
    df=df[['open','high','low','close','volume']].replace([math.inf,-math.inf],float('nan')).dropna(subset=['open','high','low','close'])
    df=df[~df.index.duplicated(keep='last')].sort_index()
    # Do not treat the still-forming minute as a confirmed closed-bar signal.
    cutoff=pd.Timestamp.now(tz="UTC").floor("min")
    if len(df) and df.index[-1]>=cutoff:
        df=df.loc[df.index<cutoff]
    df=df.loc[(df.high >= df[['open','close','low']].max(axis=1)) & (df.low <= df[['open','close','high']].min(axis=1))]
    if len(df)<60:raise ValueError('Need 60+ completed candles')
    return df


def _price(x):return round(float(x),8)


def build_plays(frame, *, entry_locations=(15,30,50,70), target_capture=90, stop_atr_buffer=.5, min_rr=1.5, risk_usd=50, usd_per_point_per_unit=1):
    if not 0 < target_capture <= 125:raise ValueError('Target capture must be within (0, 125]')
    if not 0 <= stop_atr_buffer <= 5:raise ValueError('Stop buffer out of range')
    if min_rr <= 0 or risk_usd <= 0 or usd_per_point_per_unit <= 0:raise ValueError('Risk/RR inputs must be positive')
    df=clean_bars(frame)
    cascade=weighted_cascade.assess(df)
    ladder=stacks.ladder(df)
    alignment=stacks.align(ladder)
    # Support/resistance anchored on completed 15-minute structural candles, not raw 1-minute wicks.
    major=engine.candles(df,'15m')
    if len(major)<40:raise ValueError('Need at least 40 completed 15-minute bars for structural plays')
    recent=major.tail(24)
    low=float(recent.low.min());high=float(recent.high.max());spread=high-low
    if spread<=0:raise ValueError('No structural price range')
    atr=float(engine.indicators(major).atr.iloc[-1]);atr=atr if math.isfinite(atr) and atr>0 else spread/5
    spot=float(df.close.iloc[-1]); plays=[]
    score_l=float(cascade.get('long_score',0));score_s=float(cascade.get('short_score',0))
    for side in ('LONG','SHORT'):
        for entry_pct in entry_locations:
            pct=float(entry_pct)
            if not 0<=pct<=100:raise ValueError('Entry percentages must be 0..100')
            entry=low+spread*pct/100 if side=='LONG' else high-spread*pct/100
            stop=low-atr*stop_atr_buffer if side=='LONG' else high+atr*stop_atr_buffer
            target=low+spread*target_capture/100 if side=='LONG' else high-spread*target_capture/100
            stop,target,changes=engine.repair_trade_geometry(side,entry,stop,target,atr)
            sd=abs(entry-stop);rr=abs(target-entry)/sd
            units=math.floor(risk_usd/sd/usd_per_point_per_unit*100)/100 if sd>0 else 0
            if side=='LONG':
                action='WAIT FOR PULLBACK' if spot>entry else 'WAIT FOR RECLAIM / CONFIRMATION'
                confirmation=alignment['signal']=='LONG_CANDIDATE'
            else:
                action='WAIT FOR BOUNCE' if spot<entry else 'WAIT FOR REJECTION / CONFIRMATION'
                confirmation=alignment['signal']=='SHORT_CANDIDATE'
            plays.append(dict(id=f'{side}-{round(pct,2)}',direction=side,entry_pct=pct,entry=_price(entry),stop=_price(stop),target=_price(target),rr=round(rr,2),units=units,planned_loss=round(units*sd*usd_per_point_per_unit,2),score=score_l if side=='LONG' else score_s,confirmation=confirmation,eligible=bool(confirmation and rr>=min_rr),status=action,adjustments=changes,style='Deep stack' if pct<=20 else 'Balanced' if pct<=50 else 'Confirmation'))
    # Explicit terminal conversion ideas: the observed structural extremes and
    # modeled 15m 2R incentives are hypotheses, not order-book stop inventories.
    for side, label, trigger, bounce_target, confirms in (
        ('LONG','Bottom fall-off reversal',low,low+2*atr,alignment['signal']=='LONG_CANDIDATE'),
        ('SHORT','Top squeeze reversal',high,high-2*atr,alignment['signal']=='SHORT_CANDIDATE'),
    ):
        entry=float(trigger)
        stop=entry-atr*max(stop_atr_buffer,0.25) if side=='LONG' else entry+atr*max(stop_atr_buffer,0.25)
        target=float(bounce_target)
        stop,target,changes=engine.repair_trade_geometry(side,entry,stop,target,atr)
        stopdist=abs(entry-stop);rr=abs(target-entry)/stopdist
        units=math.floor(risk_usd/stopdist/usd_per_point_per_unit*100)/100
        plays.append(dict(id='BOTTOM-FALLOFF' if side=='LONG' else 'TOP-SQUEEZE',direction=side,
            entry_pct=0.0,entry=_price(entry),stop=_price(stop),target=_price(target),rr=round(rr,2),
            units=units,planned_loss=round(units*stopdist*usd_per_point_per_unit,2),
            score=score_l if side=='LONG' else score_s,confirmation=bool(confirms),
            eligible=bool(confirms and rr>=min_rr),status='WAIT FOR MAJOR/MINOR CONVERSION',
            adjustments=changes,style=label))
    return {'price':_price(spot),'range_low':_price(low),'range_high':_price(high),'atr_15m':_price(atr), 'cascade':cascade,'ladder':ladder,'alignment':alignment,'plays':plays,
            'volume_note':'Volume is the source feed activity proxy; neither hidden stop inventories nor dealer ownership are observable.'}
