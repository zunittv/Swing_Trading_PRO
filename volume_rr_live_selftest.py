from __future__ import annotations
import sys, types
sys.modules.setdefault('yfinance', types.ModuleType('yfinance'))
import pandas as pd
from volume_rr_live import _analyze_timeframe, _group_summary


def build():
    idx=pd.date_range('2026-09-04 09:30',periods=40,freq='5min',tz='America/New_York')
    closes=[]
    p=100.0
    for i in range(40):
        if i < 8: p += 0.7
        elif i < 20: p -= 0.9
        elif i < 29: p += 0.55
        else: p -= 0.15
        closes.append(p)
    opens=[100.0]+closes[:-1]
    highs=[max(o,c)+0.25 for o,c in zip(opens,closes)]
    lows=[min(o,c)-0.25 for o,c in zip(opens,closes)]
    vol=[1e6+(i%5)*2e5 for i in range(40)]
    frame=pd.DataFrame({'Open':opens,'High':highs,'Low':lows,'Close':closes,'Volume':vol},index=idx)
    # 1m data around same period with heavier red on decline, green on bounce.
    midx=pd.date_range('2026-09-04 09:30',periods=200,freq='1min',tz='America/New_York')
    mclose=[]; q=100
    for i in range(200):
        parent=i//5
        target=closes[min(parent,39)]
        q += (target-q)*0.45
        mclose.append(q)
    mopen=[100]+mclose[:-1]
    mh=[max(o,c)+.05 for o,c in zip(mopen,mclose)]
    ml=[min(o,c)-.05 for o,c in zip(mopen,mclose)]
    mv=[2e5+(i%7)*3e4 for i in range(200)]
    one=pd.DataFrame({'Open':mopen,'High':mh,'Low':ml,'Close':mclose,'Volume':mv},index=midx)
    return frame,one


def main():
    frame,one=build()
    r=_analyze_timeframe('5m',frame,one,float(frame.Close.iloc[-1]),12)
    assert r['available']
    assert r['seller_cohorts']>0 and r['buyer_cohorts']>0
    assert r['seller_tp_band'] and r['high_buyer_stop_band']
    assert r['new_seller_2r']['entry_2r'] == r['short_2r_entry']
    assert r['new_seller_2r']['stop'] == r['recent_high_close']
    assert r['new_seller_2r']['target_2r'] == r['recent_low_close']
    assert 0 <= r['fresh_seller_score'] <= 100
    assert r['low_seller_cohorts'] >= 0
    if r['low_seller_cohorts'] > 0:
        assert r['low_seller_entry_band'] and r['low_seller_stop_band'] and r['low_seller_tp_band']
        assert 0 <= r['low_seller_squeeze_score'] <= 100
    assert r['recent_low_close'] < r['recent_high_close']
    assert r['long_2r_entry'] < r['short_2r_entry']
    assert 0 <= r['alignment_score'] <= 100
    assert any(c['confirmation_source']=='1m confirmed' for c in r['cohorts'])
    rows=[{**r,'group':'MINOR'},{**r,'timeframe':'1h','group':'MAJOR'}]
    assert _group_summary(rows,'MINOR')['available']
    assert _group_summary(rows,'MAJOR')['available']
    print('Live multi-timeframe 2R incentive self-test: PASSED')

if __name__=='__main__': main()
