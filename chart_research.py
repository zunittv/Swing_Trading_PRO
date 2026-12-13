"""Shared, local-only OHLCV chart research. No quote/chain/history requests here.

All overlays are snapshot estimates from the chart window, not historical signals
at every candle, measured order flow, or visible resting orders.
"""
from __future__ import annotations

from functools import lru_cache
import math
import copy
import numpy as np
import pandas as pd

from volume_positioning import analyze_volume_positioning_from_frames

BUY = '#39c99b'
SELL = '#f07886'
NEUTRAL = '#a9b7cf'
GOLD = '#e6b85d'
PURPLE = '#b49af5'
MAX_BARS = 480
LAYERS = ['Volume by price', 'Pressure zones', 'Stop / TP stacks', 'Low-volume nodes', 'Volume bars']
GUIDE = ('All overlays are inferred from the latest loaded chart window (up to 480 valid candles). '
         'Green/red volume at price is estimated from OHLCV, not trade aggressor data. '
         'POC is the largest recency-weighted volume bin; LVNs are local low-volume troughs. '
         'Demand/supply and stop/TP stacks are modeled incentives, not actual orders. '
         'Stack weights are model points, not shares/contracts; overlapping sources are not independent evidence. '
         'Spot FX/metals may report tick counts; crypto volume is venue/provider-specific. '
         'Levels describe the end of the window, not levels known at earlier candles. '
         'No new market-data requests are made. Manual prices and trade plans are not changed.')


def _number(v, default=None):
    try:
        v = float(v)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def normalize_bars(data):
    """Accept OHLCV dataframe or Compact chart_rows; never invent volume."""
    if data is None:
        return pd.DataFrame()
    frame = data.copy() if isinstance(data, pd.DataFrame) else pd.DataFrame(data)
    if frame.empty or isinstance(frame.columns, pd.MultiIndex):
        return pd.DataFrame()
    frame = frame.rename(columns={c: str(c).strip().capitalize() for c in frame.columns})
    if 'Time' in frame:
        frame.index = pd.to_datetime(frame.pop('Time'), errors='coerce', utc=True)
    elif not isinstance(frame.index, pd.DatetimeIndex):
        return pd.DataFrame()
    else:
        frame.index = pd.to_datetime(frame.index, errors='coerce', utc=True)
    if not all(c in frame for c in ['Open', 'High', 'Low', 'Close']):
        return pd.DataFrame()
    if 'Volume' not in frame:
        frame['Volume'] = np.nan
    frame = frame[['Open', 'High', 'Low', 'Close', 'Volume']].apply(pd.to_numeric, errors='coerce')
    frame = frame[~frame.index.isna()].sort_index()
    frame = frame[~frame.index.duplicated(keep='last')]
    ohlc = frame[['Open','High','Low','Close']]
    good = np.isfinite(ohlc).all(axis=1) & (ohlc > 0).all(axis=1)
    good &= (frame.High >= ohlc[['Open','Close','Low']].max(axis=1)) & (frame.Low <= ohlc[['Open','Close','High']].min(axis=1))
    frame = frame.loc[good].copy()
    frame['Volume'] = frame.Volume.where(np.isfinite(frame.Volume) & (frame.Volume >= 0))
    return frame


def analyze_chart_bars(data, ticker='', timeframe='', lookback=MAX_BARS):
    frame = normalize_bars(data).tail(max(12, min(MAX_BARS, int(lookback))))
    if frame.empty:
        return {'available': False, 'ticker': str(ticker), 'timeframe': str(timeframe), 'reason': 'No valid timestamped price bars.'}
    # Values, not symbol alone, identify the snapshot; NaN becomes None for cache equality.
    rows = tuple((ts.isoformat(), *(_number(v) for v in row)) for ts, row in zip(frame.index, frame.to_numpy()))
    try:
        return copy.deepcopy(_cached_analysis(str(ticker), str(timeframe), rows))
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        return {'available': False, 'reason': f'Bar analysis could not be calculated ({type(exc).__name__}).'}


@lru_cache(maxsize=12)
def _cached_analysis(ticker, timeframe, rows):
    frame = normalize_bars([dict(zip(('time','open','high','low','close','volume'), row)) for row in rows])
    spot = float(frame.Close.iloc[-1]); n = len(frame)
    base = dict(ticker=ticker, timeframe=timeframe, bars=n, start=frame.index[0].isoformat(), end=frame.index[-1].isoformat(), spot=spot,
                source='Chart OHLCV only', volume_coverage_pct=round(100*frame.Volume.notna().mean(),1))
    # A zero-volume price feed is not evidence of balanced pressure.
    valid = frame.dropna(subset=['Volume'])
    if n < 12 or len(valid) < 12 or (valid.Volume > 0).sum() < 5 or valid.Volume.sum() <= 0:
        return {**base, 'available':False, 'reason':'Need at least 12 volume-bearing bars, including 5 with positive volume.'}
    if len(valid) / n < .8:
        return {**base, 'available':False, 'reason':'Volume coverage below 80%; pressure withheld.'}
    if float(valid.High.max()) <= float(valid.Low.min()):
        return {**base, 'available':False, 'reason':'Price range is flat; no defensible price-at-volume distribution.'}
    # Use the chart interval itself for ATR/technical context, not unrelated daily data.
    span_days = max((valid.index[-1]-valid.index[0]).total_seconds()/86400, .01)
    cfg = {'volume_pressure_bars_only': True, 'volume_pressure_bins': 32,
           'volume_pressure_half_life_days': max(.25, span_days/2), 'volume_pressure_interval': timeframe}
    result = analyze_volume_positioning_from_frames(ticker, valid, valid, current_price=spot, gex=None, config=cfg)
    if not result.get('available'):
        return {**base, 'available':False, 'reason':result.get('reason','Pressure unavailable')}
    profile = result['volume_profile']
    # Reject a profile if rounding destroys the price grid (e.g. micro-priced coins).
    if len(set(r['center'] for r in profile)) != len(profile):
        return {**base,'available':False,'reason':'Price bins below pressure engine precision; no misleading overlay drawn.'}
    lvns = []
    for a,b,c in zip(profile, profile[1:], profile[2:]):
        v = b['weighted_volume']; left = a['weighted_volume']; right = c['weighted_volume']
        if min(left,right) > 0 and v < .65*min(left,right) and b['volume_strength'] < 45:
            lvns.append({'price':b['center'],'low':b['low'],'high':b['high'],'volume_strength':b['volume_strength'],
                         'contrast':round(1-v/min(left,right),3)})
    lvns.sort(key=lambda r: (-r['contrast'],abs(r['price']-spot)))
    # Keep all model clusters in the audit table; chart selects nearby ones only.
    stacks = []
    for r in result['pressure_clusters']:
        sources = r.get('sources',[])
        is_stop_tp = any('stop' in s.lower() or 'tp' in s.lower() or 'cover' in s.lower() for s in sources)
        if is_stop_tp and r['price'] > 0:
            stacks.append({**r, 'sources':' · '.join(sources)})
    return {**base, 'available':True, 'profile':profile, 'stacks':stacks, 'lvns':lvns,
            'poc':result['poc_price'], 'pressure_score':result['pressure_score'],
            'balance':result['estimated_recent_buy_sell_balance_pct'],
            'demand':result['demand_zones'], 'supply':result['supply_zones'], 'atr':result['atr14'],
            'bars_with_volume':len(valid), 'half_life_days':cfg['volume_pressure_half_life_days'],
            'long_plan':result.get('long_plan',{}), 'short_plan':result.get('short_plan',{})}


def serialize_bars(data, limit=240):
    frame = normalize_bars(data).tail(max(1, min(MAX_BARS, int(limit))))
    return [dict(zip(('time','open','high','low','close','volume'), (ts.isoformat(), *(_number(v) for v in row))))
            for ts, row in zip(frame.index, frame.to_numpy())]
