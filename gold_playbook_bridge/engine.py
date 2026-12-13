"""Price geometry and indicators used by the hosted research desk."""
import math
import numpy as np
import pandas as pd

TIMEFRAMES = {'1m':'1min','2m':'2min','5m':'5min','10m':'10min','15m':'15min','30m':'30min','1h':'1h','4h':'4h','1d':'1D'}

def candles(df,tf):
    rule=TIMEFRAMES[tf]
    result=df.resample(rule,label='left',closed='left').agg({'open':'first','high':'max','low':'min','close':'last','volume':'sum'}).dropna()
    # Provider timestamps are minute opens. Exclude an unfinished final bucket.
    if df.empty:
        return result
    end = df.index[-1] + pd.Timedelta(minutes=1)
    return result.loc[result.index + pd.Timedelta(rule) <= end]


def indicators(df):
    df=df.copy()
    close=df.close
    e12=close.ewm(span=12,adjust=False).mean();e26=close.ewm(span=26,adjust=False).mean()
    df['macd']=e12-e26;df['signal']=df.macd.ewm(span=9,adjust=False).mean();df['hist']=df.macd-df.signal
    df['mean']=close.rolling(20).mean();df['sigma']=close.rolling(20).std()
    df['z']=(close-df['mean'])/df['sigma'].replace(0,np.nan)
    tr=pd.concat([(df.high-df.low),(df.high-close.shift()).abs(),(df.low-close.shift()).abs()],axis=1).max(axis=1)
    df['atr']=tr.rolling(14).mean()
    df['bb_width']=4*df.sigma/df['mean'].replace(0,np.nan)
    df['squeeze']=df.bb_width < df.bb_width.rolling(60,min_periods=30).quantile(.2)
    return df


def repair_trade_geometry(direction, entry, stop, target, atr):
    """Reanchor crossed structural stop/target levels to the desired entry.

    Only changes levels on the wrong side of the entry. Preserves the absolute
    entry-to-original-level separation (at least an ATR-derived cushion).
    A changed stop must be fed to risk-based sizing; it never widens a LIVE stop.
    """
    entry, stop, target, atr = (float(x) for x in (entry, stop, target, atr))
    if not all(math.isfinite(x) for x in (entry, stop, target, atr)):
        raise ValueError('Trade geometry needs finite prices and ATR')
    if entry <= 0 or atr <= 0 or direction not in ('LONG', 'SHORT'):
        raise ValueError('Trade geometry needs positive entry/ATR and LONG or SHORT')
    gap = max(atr * .25, min(.01,entry * .0001))
    changes = []
    if direction == 'LONG':
        if stop >= entry:
            stop = entry - max(abs(stop - entry), gap)
            changes.append('Stop recalculated below selected LONG entry')
        if target <= entry:
            target = entry + max(abs(target - entry), gap)
            changes.append('Target recalculated above selected LONG entry')
    else:
        if stop <= entry:
            stop = entry + max(abs(stop - entry), gap)
            changes.append('Stop recalculated above selected SHORT entry')
        if target >= entry:
            target = entry - max(abs(target - entry), gap)
            changes.append('Target recalculated below selected SHORT entry')
    # Avoid invalid negative target/stop prices after a large extrapolation.
    if min(stop, target) <= 0:
        raise ValueError('Recalculated stop or target is nonpositive; change structural percentages')
    return stop, target, changes
