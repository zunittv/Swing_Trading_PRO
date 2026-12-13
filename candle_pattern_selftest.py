from __future__ import annotations
import sys, types
sys.modules.setdefault("yfinance", types.ModuleType("yfinance"))
import pandas as pd
from candle_pattern_live import analyze_pattern_timeframe, build_pattern_plan

def build():
    idx=pd.date_range("2026-09-03 07:00",periods=40,freq="15min",tz="America/New_York")
    closes=[]
    p=143.2
    for i in range(40):
        if i<6: p-=0.10
        elif i<13: p+=0.55
        elif i<17: p-=0.22
        elif i<26: p+=0.35
        else: p-=0.12
        closes.append(p)
    opens=[143.3]+closes[:-1]
    highs=[max(o,c)+0.18 for o,c in zip(opens,closes)]
    lows=[min(o,c)-0.18 for o,c in zip(opens,closes)]
    vols=[1.0e6+(i%5)*2.5e5 for i in range(40)]
    frame=pd.DataFrame({"Open":opens,"High":highs,"Low":lows,"Close":closes,"Volume":vols},index=idx)

    midx=pd.date_range("2026-09-03 07:00",periods=600,freq="1min",tz="America/New_York")
    mclose=[]; q=143.3
    for i in range(600):
        parent=min(i//15,39)
        target=closes[parent]
        q += (target-q)*0.18
        mclose.append(q)
    mopen=[143.3]+mclose[:-1]
    mh=[max(o,c)+0.04 for o,c in zip(mopen,mclose)]
    ml=[min(o,c)-0.04 for o,c in zip(mopen,mclose)]
    mv=[90000+(i%11)*15000 for i in range(600)]
    one=pd.DataFrame({"Open":mopen,"High":mh,"Low":ml,"Close":mclose,"Volume":mv},index=midx)
    return frame,one

def main():
    frame,one=build()
    cp=float(frame.Close.iloc[-1])
    r=analyze_pattern_timeframe(
        "15m",frame,one,cp,bars=14,buyer_major_risk=143.33,seller_major_risk=148.0,
        logic_context={
            "volume_pressure_bias":"LONG",
            "volume_pressure_score":38.0,
            "demand_strength":76.0,
            "supply_strength":42.0,
            "pressure_zone_balance":34.0,
        },
    )
    assert r["available"]
    assert abs(r["buyer_major_risk"]["price"]-143.33)<1e-9
    assert abs(r["seller_major_risk"]["price"]-148.0)<1e-9
    assert r["events"]
    assert r.get("pressure_zone_context") is not None
    assert r["pressure_zone_context"]["demand_strength"] == 76.0
    assert any("Volume Pressure" in x for x in r.get("logic_adjustments",[]))
    assert all(e["buyer_volume_est"]>0 and e["seller_volume_est"]>0 for e in r["events"])
    assert any(e["buyer_tp_2r"] is not None for e in r["events"])
    assert any(e["seller_tp_2r"] is not None for e in r["events"])
    if r["current_buyer"]:
        assert r["current_buyer"]["tp_2r"] > cp
    if r["current_seller"]:
        assert r["current_seller"]["tp_2r"] < cp
    result={"current_price":cp,"timeframes":[r],"pattern_alignment_score":r["pattern_score"]}
    plan=build_pattern_plan(result,["15m"])
    assert plan["available"]
    assert plan["direction"] in {"LONG","SHORT","WAIT"}
    print("V44 candle Pattern + Volume Pressure compatibility self-test: PASSED")

if __name__=="__main__":
    main()
