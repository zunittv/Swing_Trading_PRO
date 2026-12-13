"""Shared bar-derived multi-timeframe confluence. Research only; no trade execution.

A vote is one distinct timeframe per price zone and direction, not one order.
No current data is used after the chart's as-of cutoff. Fetches are explicit,
through the existing market router, never from a live chart refresh loop.
"""
from __future__ import annotations
import math
from functools import lru_cache
import numpy as np
import pandas as pd



TFS = ['1m','2m','3m','5m','10m','15m','30m','1h','4h','1d','1w']
MINUTES = dict(zip(TFS,[1,2,3,5,10,15,30,60,240,1440,10080]))
LOOKBACK_DAYS = {'1m':6,'2m':14,'3m':6,'5m':30,'10m':30,'15m':40,'30m':55,'1h':90,'4h':180,'1d':400,'1w':2000}
DEFAULT_TFS = ['5m','15m','1h','4h','1d']
MAX_TFS = len(TFS)
BUY='#39c99b'; SELL='#f07886'; MIXED='#e6b85d'
GUIDE = ('Each timeframe is analyzed separately from its own OHLCV bars. Levels are grouped only if the full '
         'price-zone width is within your tolerance; one timeframe can contribute at most one BUY or SELL vote to a zone. '
         'A vote requires at least 20% of that timeframe’s strongest directional stack. Same-side alignment counts distinct '
         'timeframes, not contracts, and is not a probability. Multiple timeframes often share the same trades. '
         'BUY means modeled buying/covering/squeeze flow at a level; SELL means modeled selling/flush flow. '
         'An opposing stack can stall a move; a same-side stack can reinforce it. Neither is an entry signal or actual resting orders. '
         'Historical secondary bars are conservatively cut off before the chart timestamp; the base chart uses its displayed snapshot. '
         'Missing data is not neutral data. Current prices, manual overrides and saved trade rules are not modified.')


def num(v, default=None):
    try:
        f=float(v); return f if math.isfinite(f) else default
    except (ValueError,TypeError):return default


def tf_name(tf):
    s=str(tf or '').strip().lower()
    return {'60m':'1h','day':'1d','week':'1w'}.get(s,s)


def utc(t):
    return pd.to_datetime(t,utc=True,errors='coerce')


def selected_tfs(tfs):
    return [tf for tf in TFS if tf in {tf_name(x) for x in tfs}]


def context_key(ctx):
    return (str(ctx.get('ticker','')).upper(),tf_name(ctx.get('timeframe')),str(ctx.get('end','')),str(ctx.get('start','')))


def compact_frames(analysis):
    frames={tf_name(r.get('timeframe')):r['chart_rows'] for r in (analysis.get('cascade') or {}).get('timeframes',[]) if r.get('chart_rows')}
    frames.update({tf_name(tf):v['chart_rows'] for tf,v in (analysis.get('volume_pressure') or {}).items() if isinstance(v,dict) and v.get('chart_rows')})
    return frames


def _complete_frame(frame, tf, cutoff):
    from chart_research import normalize_bars
    f=normalize_bars(frame)
    # Label is treated as start, including resampled daily/weekly bars. Conservative.
    if not f.empty:
        f=f.loc[(f.index + pd.Timedelta(minutes=MINUTES[tf])) <= cutoff]
    return f.tail(480)


@lru_cache(maxsize=36)
def _history(symbol,tf,cutoff_iso,extended):
    from inverse_chart import load_chart_frame
    cutoff=utc(cutoff_iso)
    f=load_chart_frame(symbol,tf,start=cutoff-pd.Timedelta(days=LOOKBACK_DAYS[tf]),end=cutoff,include_extended=extended)
    return _complete_frame(f,tf,cutoff)


def load_contexts(ticker,tfs,base=None,asof=None,extended=True,refresh=False,existing_frames=None,fetch_missing=True):
    from chart_research import analyze_chart_bars
    from market_data import normalize_symbol
    symbol=normalize_symbol(ticker)
    if not symbol: return {}
    base=base or {}; cutoff=utc(asof if asof is not None else base.get('end'))
    if pd.isna(cutoff):cutoff=pd.Timestamp.now(tz='UTC').floor('min')
    cutoff=min(cutoff,pd.Timestamp.now(tz='UTC'))
    if refresh:_history.cache_clear()
    out={}
    for tf in selected_tfs(tfs):
        if (tf==tf_name(base.get('timeframe')) and str(base.get('ticker','')).upper()==symbol.upper()
                and base.get('available') and str(base.get('end','')) and utc(base.get('end'))<=cutoff):
            out[tf]={**base,'origin':'Existing chart bars'}; continue
        local={tf_name(k):v for k,v in (existing_frames or {}).items()}.get(tf)
        if local is not None and extended:
            ctx=analyze_chart_bars(_complete_frame(local,tf,cutoff),symbol,tf)
            ok,_=_valid_context(ctx,tf,cutoff)
            if ok:
                out[tf]={**ctx,'origin':'Existing analysis bars'};continue
        if not fetch_missing:
            out[tf]={'available':False,'reason':'Not loaded in this analysis; select Analyze / refresh to request history','origin':'Not requested'};continue
        try:
            f=_history(symbol,tf,cutoff.isoformat(),bool(extended))
            ctx=analyze_chart_bars(f,symbol,tf)
            out[tf]={**ctx,'origin':'Additional routed OHLCV'}
        except Exception as exc:
            out[tf]={'available':False,'reason':f'History request failed ({type(exc).__name__})','origin':'Additional routed OHLCV'}
    return out


def _valid_context(ctx,tf,asof):
    if not ctx.get('available'):return False,str(ctx.get('reason','Insufficient bars'))
    end=utc(ctx.get('end')); cutoff=utc(asof)
    if pd.isna(end) or pd.isna(cutoff) or end>cutoff:return False,'Timestamp missing or after cutoff'
    # A weekend/holiday may legitimately have no bars; flag long gaps, never label live.
    max_gap=pd.Timedelta(days=max(4,MINUTES[tf]/1440*3))
    if cutoff-end>max_gap:return False,'Bar snapshot too old for comparison'
    if not num(ctx.get('spot'),0)>0:return False,'Invalid closing price'
    return True,''


def build_alignment(contexts,reference,tolerance,asof):
    """Bounded-width zones, normalized per timeframe, equal-weight TF votes."""
    reference=num(reference,0); tol=num(tolerance,0)
    if reference<=0 or tol<=0:raise ValueError('Positive reference price and tolerance required.')
    rows=[]; points=[]; valid={}
    for tf in selected_tfs(contexts):
        c=contexts[tf]; ok,reason=_valid_context(c,tf,asof)
        rows.append({'timeframe':tf,'status':'Available' if ok else reason,'bars':c.get('bars',0),'last_bar':c.get('end'),
                     'source':c.get('origin',c.get('source','')),'close':c.get('spot'), 'pressure_score':c.get('pressure_score') if ok else None,
                     'buy_sell_imbalance_pct':c.get('balance') if ok else None,'poc':c.get('poc') if ok else None,'atr':c.get('atr') if ok else None})
        if not ok:continue
        valid[tf]=c
        stacks=c.get('stacks') or []
        # Normalize relative strength within each TF using one common denominator for both sides.
        scale=max([max(num(r.get('buy_pressure'),0),num(r.get('sell_pressure'),0)) for r in stacks]+[0])
        if scale<=0:continue
        for r in stacks:
            p=num(r.get('price'),0); b=max(0,num(r.get('buy_pressure'),0))/scale; s=max(0,num(r.get('sell_pressure'),0))/scale
            if p<=0 or max(b,s)<.2:continue
            points.append(dict(timeframe=tf,price=p,buy=b if b>=.2 else 0,sell=s if s>=.2 else 0,sources=r.get('sources','')))
    groups=[]
    for p in sorted(points,key=lambda q:q['price']):
        if not groups or p['price']-groups[-1][0]['price']>tol+1e-10:groups.append([p])
        else:groups[-1].append(p)
    zones=[]
    for group in groups:
        per={}
        for p in group:
            d=per.setdefault(p['timeframe'],{'buy':0.,'sell':0.})
            d['buy']=max(d['buy'],p['buy']);d['sell']=max(d['sell'],p['sell'])
        # Both sides in one TF can coexist; net normalized score highlights the conflict.
        buy_tfs=[tf for tf in TFS if per.get(tf,{}).get('buy',0)>0]
        sell_tfs=[tf for tf in TFS if per.get(tf,{}).get('sell',0)>0]
        both=set(buy_tfs)&set(sell_tfs)
        buy_only=len(buy_tfs)-len(both);sell_only=len(sell_tfs)-len(both)
        buy=sum(d['buy'] for d in per.values());sell=sum(d['sell'] for d in per.values())
        net=(buy-sell)/max(buy+sell,1e-12)
        pmin=group[0]['price'];pmax=group[-1]['price'];center=(pmin+pmax)/2
        # Strict same-side consensus excludes opposing votes from the confirming count.
        if buy_only>=2 and not sell_tfs:label='BUY alignment'
        elif sell_only>=2 and not buy_tfs:label='SELL alignment'
        elif buy_tfs and sell_tfs:label='Mixed / conflict'
        else:label='Single timeframe'
        zones.append({'price':center,'low':pmin,'high':pmax,'distance_pct':100*(center/reference-1),
                      'timeframe_count':len(per),'buy_count':len(buy_tfs),'sell_count':len(sell_tfs),'mixed_count':len(both),
                      'buy_timeframes':', '.join(buy_tfs),'sell_timeframes':', '.join(sell_tfs),'buy_only_count':buy_only,'sell_only_count':sell_only,
                      'net_index':100*net,'label':label,'per_tf':per,'evidence':group})
    return {'ticker':next((str(c.get('ticker','')) for c in valid.values() if c.get('ticker')),''),'asof':str(asof),
            'reference':reference,'tolerance':tol,'coverage':rows,'valid':valid,'zones':zones,'selected':selected_tfs(contexts)}


def selected_zones(result,minimum=2,limit=20,direction='Both'):
    zones=[z for z in result.get('zones',[]) if z['timeframe_count']>=minimum]
    if direction=='BUY':zones=[z for z in zones if z['buy_count']>=minimum]
    if direction=='SELL':zones=[z for z in zones if z['sell_count']>=minimum]
    # Most distinct confirmations, then proximity. Return price order for plotting.
    return sorted(sorted(zones,key=lambda z:(-z['timeframe_count'],abs(z['distance_pct'])))[:limit],key=lambda z:z['price'])


def scenario_paths(result,anchor,stages=4,mode='Both',settings=None):
    """Separate native cascade scenarios with local TF stop-distance risk, common anchor.

    The anchor is hypothetical and does not rebase any observed price levels. No live seeds.
    """
    from volume_positioning import simulate_stack_conversion_cascade
    anchor=num(anchor,0); stages=max(1,min(8,int(stages))); settings=settings or {}
    out=[]; skips=[]
    if anchor<=0:return out,[{'reason':'Invalid scenario anchor'}]
    for tf,c in result['valid'].items():
        atr=num(c.get('atr'),0); close=num(c.get('spot'),0)
        if atr<=0 or close<=0 or abs(anchor-close)>max(4*atr,.05*close):
            skips.append({'timeframe':tf,'reason':'Anchor too far from recent structure or ATR unavailable'});continue
        risks={}
        for side in ('LONG','SHORT'):
            plan=c.get(side.lower()+'_plan') or {}; entry=num(plan.get('reference_entry'));stop=num(plan.get('stop'));target=num(plan.get('target_2r'))
            if entry is None or stop is None or target is None or min(entry,stop,target)<=0:continue
            risk=entry-stop if side=='LONG' else stop-entry
            target_ok=target>entry if side=='LONG' else target<entry
            max_risk=min(4*atr,.15*anchor,anchor/(2*stages+2)*.95)
            if risk>0 and target_ok and risk<=max_risk:
                ladder=[risk]
                for r in c.get('stacks',[]):
                    src=str(r.get('sources','')).lower();p=num(r.get('price'),0)
                    correct=('long stop' in src or "buyers' estimated stops" in src) if side=='LONG' else ('short stop' in src or "shorts' estimated stops" in src)
                    d=close-p if side=='LONG' else p-close
                    if correct and d>=max(atr*.12,close*.00001) and d<=max_risk and all(abs(d-x)>max(atr*.1,close*.00001) for x in ladder):ladder.append(d)
                risks[side]=sorted(sorted(ladder,key=lambda x:abs(x-risk))[:3])
        for path in ('UP','DOWN') if mode=='Both' else (mode,):
            first='LONG' if path=='UP' else 'SHORT';other='SHORT' if first=='LONG' else 'LONG'
            if not all(s in risks for s in (first,other)):
                skips.append({'timeframe':tf,'path':path,'reason':'Invalid or distant structural risk; no fabricated fallback'});continue
            specs=[{'side':first if i%2==0 else other,'risk_values':risks[first if i%2==0 else other],'risk_mode':'ABSOLUTE'} for i in range(stages)]
            try:
                sim=simulate_stack_conversion_cascade(anchor,'MTF scenario',specs,merge_tolerance=result['tolerance'],rr_multiple=2,
                    path_mode=path,max_paths=250,max_audit_rows=1000,**settings)
                steps=[{'stage':0,'price':anchor,'direction':path,'reversal':False}]
                for s in sim.get('stages',[]):
                    p=num(s.get('dominant_price'),0)
                    if p<=0:break
                    steps.append({'stage':s['stage'],'price':p,'direction':s.get('path_direction'),'reversal':bool(s.get('reversal'))})
                if len(steps)<2:
                    skips.append({'timeframe':tf,'path':path,'reason':'No resolved cascade stage'});continue
                events=[{'stage':r['stage'],'price':float(r['price']),'flow':r['flow'],'type':r.get('conversion_type','')} for r in sim.get('graph_rows',[]) if r.get('flow') in ('BUY','SELL') and num(r.get('price'),0)>0]
                out.append({'timeframe':tf,'path':path,'long_risk':risks['LONG'],'short_risk':risks['SHORT'],'steps':steps,'events':events})
            except (ValueError,ArithmeticError,KeyError,TypeError) as exc:skips.append({'timeframe':tf,'path':path,'reason':str(exc)})
    return out,skips

def stage_confluence(paths,tolerance):
    """Same starting branch + same stage + same modeled move direction; distinct TFs."""
    rows=[]
    for branch in ('UP','DOWN'):
        for stage in sorted({s['stage'] for p in paths if p['path']==branch for s in p['steps'] if s['stage']>0}):
            pts=sorted([(s['price'],p['timeframe'],s['direction']) for p in paths if p['path']==branch for s in p['steps'] if s['stage']==stage],key=lambda x:x[0]); groups=[]
            for q in pts:
                if not groups or q[0]-groups[-1][0][0]>tolerance+1e-10:groups.append([q])
                else:groups[-1].append(q)
            for g in groups:
                if len({q[1] for q in g})<2:continue
                dirs={q[2] for q in g}; rows.append({'start_branch':branch,'stage':stage,'zone_low':g[0][0],'zone_high':g[-1][0],'timeframes':', '.join(q[1] for q in g),'count':len(g),'movement_agreement':next(iter(dirs)) if len(dirs)==1 else 'Mixed'})
    return rows

def conversion_confluence(paths,tolerance):
    rows=[]
    for branch in ('UP','DOWN'):
        for flow in ('BUY','SELL'):
            pts=sorted([(e['price'],p['timeframe'],e['stage'],e['type']) for p in paths if p['path']==branch for e in p.get('events',[]) if e['flow']==flow],key=lambda x:x[0]); groups=[]
            for q in pts:
                if not groups or q[0]-groups[-1][0][0]>tolerance+1e-10:groups.append([q])
                else:groups[-1].append(q)
            for g in groups:
                tfs=selected_tfs([q[1] for q in g]);
                if len(tfs)<2:continue
                rows.append({'start_branch':branch,'conversion_flow':flow,'zone_low':g[0][0],'zone_high':g[-1][0],
                             'distinct_timeframes':len(tfs),'timeframes':', '.join(tfs), 'stages':', '.join(str(x) for x in sorted({q[2] for q in g})),
                             'event_types':', '.join(sorted({str(q[3]) for q in g}))})
    return sorted(rows,key=lambda r:(-r['distinct_timeframes'],r['zone_low']))
