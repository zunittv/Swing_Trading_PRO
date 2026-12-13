from __future__ import annotations

import numpy as np
import pandas as pd

from volume_positioning import (
    CASCADE_STANDARD_RISK_LADDER,
    _cascade_effective_risk_ladder,
    simulate_stack_conversion_cascade,
)
from cascade_backtest import run_xauusd_cascade_backtest


def _frame(rows: int = 5200) -> pd.DataFrame:
    idx=pd.date_range("2026-08-01",periods=rows,freq="1min",tz="UTC")
    t=np.arange(rows,dtype=float)
    close=3000.0+0.012*t+2.2*np.sin(t/29.0)+0.8*np.sin(t/7.0)
    open_=np.r_[close[0],close[:-1]]
    wiggle=0.42+0.18*(1+np.sin(t/11.0))
    high=np.maximum(open_,close)+wiggle
    low=np.minimum(open_,close)-wiggle
    vol=100+20*(1+np.sin(t/17.0))
    return pd.DataFrame({"Open":open_,"High":high,"Low":low,"Close":close,"Volume":vol},index=idx)


def run() -> None:
    frame=_frame()
    eff,meta=_cascade_effective_risk_ladder("XAUUSD",list(CASCADE_STANDARD_RISK_LADDER),frame,"5m",target_atr_fraction=0.33)
    assert meta["atr"]>0 and meta["scale"]>=1
    assert abs(float(np.median(eff))-float(meta["target_median"]))<0.02
    eff42,meta42=_cascade_effective_risk_ladder("XAU/USD",list(CASCADE_STANDARD_RISK_LADDER),frame,"15m",target_atr_fraction=0.42)
    assert meta42["atr_fraction"]==0.42 and np.median(eff42)>=np.median(eff)
    eq,eqmeta=_cascade_effective_risk_ladder("ORCL",list(CASCADE_STANDARD_RISK_LADDER),frame,"5m",target_atr_fraction=0.42)
    assert eq==list(CASCADE_STANDARD_RISK_LADDER) and eqmeta["scale"]==1.0

    stages=[{"side":"SHORT","risk_values":[0.03,0.05,0.075,0.15,0.30],"risk_mode":"ABSOLUTE"}]
    legacy=simulate_stack_conversion_cascade(
        3000,"DOWNSIDE FLUSH",stages,path_mode="DOWN",reversal_threshold=0.60,
        continuation_reserve_factor=0.0,min_reversal_cluster_share=0.0,sequential_confirmation=False,
    )
    confirmed=simulate_stack_conversion_cascade(
        3000,"DOWNSIDE FLUSH",stages,path_mode="DOWN",reversal_threshold=0.60,
        continuation_reserve_factor=0.35,min_reversal_cluster_share=0.10,sequential_confirmation=True,
    )
    lc=legacy["simulated_candles"][0]; cc=confirmed["simulated_candles"][0]
    assert lc["reversal"] is True and cc["reversal"] is True
    assert cc["dominant_event_price"]<lc["dominant_event_price"]  # confirmation waits for more stacked conversions
    assert cc["continuation_reserve_weight"]>0
    assert cc["counterflow_ratio"]<lc["counterflow_ratio"]

    bt=run_xauusd_cascade_backtest(frame,optimize=False,max_anchors_per_tf=60)
    assert bt["available"] is True
    assert all(tf in bt["timeframes"] for tf in ("1m","5m","15m","30m"))
    assert "should_apply_tuned" in bt and "baseline_test" in bt and "tuned_test" in bt
    for tf in ("1m","5m","15m","30m"):
        assert bt["baseline_test"][tf]["modeled_conversion_points"]>=0
        assert 0.0<=bt["baseline_test"][tf]["level_touch_rate"]<=1.0
        assert 0.0<=bt["baseline_test"][tf]["direction_accuracy"]<=1.0
    print("V57 cascade predictive mechanics: OK")


if __name__=="__main__":
    run()
