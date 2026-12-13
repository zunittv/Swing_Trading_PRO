from __future__ import annotations

"""Walk-forward validation/calibration for the XAUUSD stack-conversion cascade.

The measurable target is the model's inferred conversion geometry: whether
modeled conversion levels are reached *in order* and whether price then moves in
the cascade's predicted next direction. Hidden broker stop books are not
observable from OHLCV, so this does not claim direct knowledge of real stops.

Signal construction uses only bars available at the anchor. Parameters are
selected on chronologically earlier data and reported on a later untouched test
segment.
"""

from itertools import product
from typing import Any

import numpy as np
import pandas as pd

import market_data as yf
from volume_positioning import CASCADE_STANDARD_RISK_LADDER, simulate_stack_conversion_cascade

TF_RULES={"1m":"1min","5m":"5min","15m":"15min","30m":"30min"}


def _flat(df: pd.DataFrame | None) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    x=df.copy()
    if isinstance(x.columns,pd.MultiIndex):
        x.columns=[c[0] if isinstance(c,tuple) else c for c in x.columns]
    rename={str(c).lower():c for c in x.columns}
    out={}
    for canon in ("Open","High","Low","Close","Volume"):
        src=rename.get(canon.lower())
        if src is not None: out[src]=canon
    x=x.rename(columns=out)
    for c in ("Open","High","Low","Close"):
        if c not in x.columns: return pd.DataFrame()
        x[c]=pd.to_numeric(x[c],errors="coerce")
    if "Volume" not in x.columns:
        x["Volume"]=1.0
    x["Volume"]=pd.to_numeric(x["Volume"],errors="coerce").fillna(0.0)
    x=x.dropna(subset=["Open","High","Low","Close"])
    if not isinstance(x.index,pd.DatetimeIndex):
        for candidate in ("datetime","Datetime","timestamp","Timestamp"):
            if candidate in x.columns:
                if "timestamp" in candidate.lower() and pd.api.types.is_numeric_dtype(x[candidate]):
                    x.index=pd.to_datetime(x[candidate],unit="ms",utc=True,errors="coerce")
                else:
                    x.index=pd.to_datetime(x[candidate],utc=True,errors="coerce")
                break
    if not isinstance(x.index,pd.DatetimeIndex):
        return pd.DataFrame()
    x=x[~x.index.isna()].sort_index()
    return x[["Open","High","Low","Close","Volume"]]


def _resample(frame: pd.DataFrame, tf: str) -> pd.DataFrame:
    if tf=="1m": return frame.copy()
    return frame.resample(TF_RULES[tf],origin="start_day").agg(
        {"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"}
    ).dropna(subset=["Open","High","Low","Close"])


def _atr(frame: pd.DataFrame, n: int=14) -> pd.Series:
    h=frame["High"].astype(float); l=frame["Low"].astype(float); c=frame["Close"].astype(float)
    pc=c.shift(1)
    tr=pd.concat([(h-l).abs(),(h-pc).abs(),(l-pc).abs()],axis=1).max(axis=1)
    return tr.rolling(n,min_periods=max(5,n//2)).mean()


def _scaled_risks(atr: float, atr_fraction: float=0.33, max_risks: int=5) -> list[float]:
    base=np.array(CASCADE_STANDARD_RISK_LADDER,dtype=float)
    med=float(np.median(base))
    if not np.isfinite(atr) or atr<=0 or med<=0:
        return [float(x) for x in base[:max_risks]]
    scale=float(np.clip((atr*atr_fraction)/med,1.0,80.0))
    eff=[float(x*scale) for x in base]
    if max_risks>=len(eff): return eff
    idx=np.linspace(0,len(eff)-1,max_risks).round().astype(int)
    return sorted(set(eff[i] for i in idx))


def _anchor_kind(frame: pd.DataFrame, i: int, lookback: int=12) -> tuple[str,str]:
    """Past-only impulse/range-location seed; no future swing labels are used."""
    start=max(0,i-lookback+1)
    w=frame.iloc[start:i+1]
    if len(w)<3:
        return "DOWNSIDE STOP CLUSTER / FLUSH","DOWN"
    c0=float(w["Close"].iloc[0]); c1=float(w["Close"].iloc[-1])
    hi=float(w["High"].max()); lo=float(w["Low"].min())
    span=max(hi-lo,1e-9)
    loc=(c1-lo)/span
    impulse=(c1-c0)/max(abs(c0),1e-9)
    if impulse>0 or loc>=0.55:
        return "UPSIDE STOP CLUSTER / SQUEEZE","UP"
    return "DOWNSIDE STOP CLUSTER / FLUSH","DOWN"


def _stage_specs(direction: str, risks: list[float], stages: int=4) -> list[dict]:
    side="LONG" if direction=="UP" else "SHORT"
    out=[]
    for _ in range(max(1,int(stages))):
        out.append({"side":side,"risk_values":list(risks),"risk_mode":"ABSOLUTE"})
        side="SHORT" if side=="LONG" else "LONG"
    return out


def _first_reaction_direction(post: pd.DataFrame, endpoint: float, atr: float, threshold_atr: float=0.20) -> str:
    """Conservative post-touch direction: first unambiguous +/- threshold wins.

    The touch bar itself is excluded so OHLC ordering inside one bar cannot be
    used as future information.
    """
    threshold=max(float(atr)*float(threshold_atr),1e-9)
    up_level=endpoint+threshold; down_level=endpoint-threshold
    for _,row in post.iterrows():
        up=float(row["High"])>=up_level
        down=float(row["Low"])<=down_level
        if up and down:
            return "AMBIGUOUS"
        if up: return "UP"
        if down: return "DOWN"
    return "FLAT"


def _future_path_outcomes(
    frame: pd.DataFrame, i: int, candles: list[dict], atr: float,
    stage_horizon: int, max_stages: int=4,
) -> dict:
    total_horizon=max(stage_horizon*max_stages,stage_horizon+2)
    fut=frame.iloc[i+1:min(len(frame),i+1+total_horizon)]
    modeled=min(len(candles),max_stages)
    if fut.empty or modeled<=0:
        return {"modeled":modeled,"touched":0,"scored":0,"correct":0,"predicted_reversals":0,"reversal_correct":0,"full_path":False,"endpoint_distances":[]}

    cursor=0; touched=0; scored=0; correct=0; predicted_reversals=0; reversal_correct=0
    endpoint_distances=[]
    for candle in candles[:modeled]:
        endpoint=float(candle.get("dominant_event_price",candle.get("close",0)) or 0)
        if endpoint<=0: break
        search=fut.iloc[cursor:min(len(fut),cursor+stage_horizon)]
        touch_rel=None
        for rel,(_,row) in enumerate(search.iterrows()):
            if float(row["Low"])<=endpoint<=float(row["High"]):
                touch_rel=rel; break
        if touch_rel is None:
            break
        touch_pos=cursor+touch_rel
        touched+=1
        endpoint_distances.append(abs(endpoint-float(candle.get("open",endpoint)))/max(float(atr),1e-9))
        pred=str(candle.get("next_direction",candle.get("path_direction",""))).upper()
        if bool(candle.get("reversal")): predicted_reversals+=1

        # Start after the touch bar to avoid assuming intrabar event ordering.
        reaction=fut.iloc[touch_pos+1:min(len(fut),touch_pos+1+max(2,stage_horizon//2))]
        actual=_first_reaction_direction(reaction,endpoint,atr,0.20)
        if actual in ("UP","DOWN"):
            scored+=1
            ok=actual==pred
            correct+=int(ok)
            if bool(candle.get("reversal")) and ok:
                reversal_correct+=1
        cursor=touch_pos+1
        if cursor>=len(fut): break

    return {
        "modeled":modeled,"touched":touched,"scored":scored,"correct":correct,
        "predicted_reversals":predicted_reversals,"reversal_correct":reversal_correct,
        "full_path":bool(modeled>0 and touched==modeled),"endpoint_distances":endpoint_distances,
    }


def _anchors(frame: pd.DataFrame, tf: str, max_anchors: int=900) -> list[int]:
    stride={"1m":5,"5m":2,"15m":1,"30m":1}[tf]
    start=80; stop=len(frame)-30
    rows=list(range(start,max(start,stop),stride))
    if len(rows)>max_anchors:
        pick=np.linspace(0,len(rows)-1,max_anchors).round().astype(int)
        rows=[rows[k] for k in pick]
    return rows


def _even_subset(rows: list[int], max_rows: int) -> list[int]:
    if len(rows)<=max_rows: return list(rows)
    pick=np.linspace(0,len(rows)-1,max_rows).round().astype(int)
    return [rows[k] for k in pick]


def _evaluate(frame: pd.DataFrame, tf: str, params: dict, indices: list[int]) -> dict:
    atrs=_atr(frame,14)
    stage_horizon={"1m":18,"5m":12,"15m":8,"30m":6}[tf]
    signals=0; modeled=0; touched=0; scored=0; correct=0
    predicted_reversals=0; reversal_correct=0; full_paths=0
    endpoint_distances=[]; confidences=[]
    for i in indices:
        if i>=len(frame)-stage_horizon-2: continue
        atr=float(atrs.iloc[i]) if np.isfinite(atrs.iloc[i]) else 0.0
        if atr<=0: continue
        anchor=float(frame["Close"].iloc[i])
        kind,direction=_anchor_kind(frame,i)
        risks=_scaled_risks(atr,float(params.get("atr_fraction",0.33)),5)
        try:
            sim=simulate_stack_conversion_cascade(
                anchor_price=anchor,anchor_kind=kind,stages=_stage_specs(direction,risks,4),
                merge_tolerance=max(0.01,atr*0.04),rr_multiple=2.0,path_mode=direction,
                reversal_threshold=float(params.get("reversal_threshold",0.60)),
                continuation_reserve_factor=float(params.get("continuation_reserve_factor",0.35)),
                min_reversal_cluster_share=float(params.get("min_reversal_cluster_share",0.10)),
                sequential_confirmation=bool(params.get("sequential_confirmation",True)),
                max_paths=900,max_audit_rows=4000,
            )
        except Exception:
            continue
        candles=sim.get("simulated_candles") or []
        if not candles: continue
        signals+=1
        out=_future_path_outcomes(frame,i,candles,atr,stage_horizon,4)
        modeled+=out["modeled"]; touched+=out["touched"]; scored+=out["scored"]; correct+=out["correct"]
        predicted_reversals+=out["predicted_reversals"]; reversal_correct+=out["reversal_correct"]
        full_paths+=int(out["full_path"]); endpoint_distances.extend(out["endpoint_distances"])
        confidences.extend(float(c.get("reversal_confidence",0)) for c in candles[:4] if bool(c.get("reversal")))
    return {
        "signals":signals,"modeled_conversion_points":modeled,"touches":touched,
        "scored_after_touch":scored,"correct_direction":correct,
        "level_touch_rate":touched/max(modeled,1),
        "direction_accuracy":correct/max(scored,1),
        "full_path_rate":full_paths/max(signals,1),
        "predicted_reversals":predicted_reversals,"reversal_correct_count":reversal_correct,
        "reversal_precision_proxy":reversal_correct/max(predicted_reversals,1),
        "mean_endpoint_distance_atr":float(np.mean(endpoint_distances)) if endpoint_distances else 0.0,
        "mean_reversal_confidence":float(np.mean(confidences)) if confidences else 0.0,
    }


def _tf_composite(m: dict) -> float:
    if m.get("signals",0)<10 or m.get("scored_after_touch",0)<5:
        return -1.0
    return 0.68*float(m.get("direction_accuracy",0))+0.25*float(m.get("level_touch_rate",0))+0.07*float(m.get("full_path_rate",0))


def _score(metrics_by_tf: dict[str,dict]) -> float:
    vals=[_tf_composite(m) for m in metrics_by_tf.values()]
    vals=[x for x in vals if x>=0]
    if not vals: return -1.0
    # Reward one globally useful setting and mildly penalize TF-specific instability.
    return float(np.mean(vals)-0.08*np.std(vals))


def _robust_apply_gate(baseline: dict[str,dict], tuned: dict[str,dict], baseline_score: float, tuned_score: float) -> tuple[bool,dict]:
    diffs={}
    improved=0; severe_regressions=0
    for tf in tuned:
        b=baseline.get(tf,{}) or {}; t=tuned.get(tf,{}) or {}
        bd=float(b.get("direction_accuracy",0)); td=float(t.get("direction_accuracy",0))
        bc=_tf_composite(b); tc=_tf_composite(t)
        diffs[tf]={"direction_change":td-bd,"composite_change":tc-bc}
        improved+=int(tc>bc+0.005)
        severe_regressions+=int(td<bd-0.08)
    apply=bool(
        tuned_score>baseline_score+0.005
        and improved>=max(2,len(tuned)//2)
        and severe_regressions==0
    )
    return apply,{"timeframe_changes":diffs,"improved_timeframes":improved,"severe_direction_regressions":severe_regressions}


def run_xauusd_cascade_backtest(
    one_minute: pd.DataFrame | None=None,
    period: str="7d",
    optimize: bool=True,
    max_anchors_per_tf: int=700,
) -> dict[str,Any]:
    if one_minute is None:
        raw=yf.download("XAUUSD",period=period,interval="1m",prepost=True,auto_adjust=True,progress=False,threads=False)
        one=_flat(raw)
    else:
        one=_flat(one_minute)
    if one.empty or len(one)<500:
        return {"available":False,"reason":"Need at least 500 XAUUSD 1-minute bars for walk-forward cascade validation."}

    frames={tf:_resample(one,tf) for tf in TF_RULES}
    frames={tf:df for tf,df in frames.items() if len(df)>=120}
    if not frames:
        return {"available":False,"reason":"Insufficient bars after timeframe resampling."}

    all_idx={tf:_anchors(df,tf,max_anchors_per_tf) for tf,df in frames.items()}
    splits={}
    for tf,idx in all_idx.items():
        n=len(idx); a=int(n*0.60); b=int(n*0.80)
        splits[tf]={"train":idx[:a],"validation":idx[a:b],"test":idx[b:]}

    baseline={
        "reversal_threshold":0.60,"continuation_reserve_factor":0.0,
        "min_reversal_cluster_share":0.0,"sequential_confirmation":False,"atr_fraction":0.33,
    }
    baseline_test={tf:_evaluate(frames[tf],tf,baseline,splits[tf]["test"]) for tf in frames}

    best={
        "reversal_threshold":0.60,"continuation_reserve_factor":0.35,
        "min_reversal_cluster_share":0.10,"sequential_confirmation":True,"atr_fraction":0.33,
    }
    training_grid=[]; validation_finalists=[]
    if optimize:
        # One global setting across all TFs. The train grid is intentionally coarse;
        # only its finalists are evaluated on validation, and test stays untouched.
        grid=product(
            (0.55,0.60,0.65,0.70),
            (0.25,0.40,0.55),
            (0.08,0.15),
            (0.24,0.33,0.42),
        )
        for threshold,reserve,share,atr_fraction in grid:
            params={"reversal_threshold":threshold,"continuation_reserve_factor":reserve,
                    "min_reversal_cluster_share":share,"sequential_confirmation":True,
                    "atr_fraction":atr_fraction}
            metrics={tf:_evaluate(frames[tf],tf,params,_even_subset(splits[tf]["train"],80)) for tf in frames}
            training_grid.append((_score(metrics),params,metrics))
        training_grid.sort(key=lambda x:x[0],reverse=True)
        for train_score,params,_ in training_grid[:8]:
            metrics={tf:_evaluate(frames[tf],tf,params,splits[tf]["validation"]) for tf in frames}
            validation_finalists.append((_score(metrics),train_score,params,metrics))
        validation_finalists.sort(key=lambda x:(x[0],x[1]),reverse=True)
        if validation_finalists:
            best=validation_finalists[0][2]

    tuned_test={tf:_evaluate(frames[tf],tf,best,splits[tf]["test"]) for tf in frames}
    baseline_score=_score(baseline_test); tuned_score=_score(tuned_test)
    should_apply,gate=_robust_apply_gate(baseline_test,tuned_test,baseline_score,tuned_score)
    return {
        "available":True,"ticker":"XAUUSD","source_rows_1m":len(one),
        "start":str(one.index.min()),"end":str(one.index.max()),
        "timeframes":list(frames),"split":"60% train / 20% validation / 20% untouched chronological test",
        "baseline_parameters":baseline,"tuned_parameters":best,
        "baseline_test":baseline_test,"tuned_test":tuned_test,
        "baseline_score":baseline_score,"tuned_score":tuned_score,
        "score_improvement":tuned_score-baseline_score,
        "training_score":training_grid[0][0] if training_grid else None,
        "validation_score":validation_finalists[0][0] if validation_finalists else None,
        "should_apply_tuned":should_apply,"apply_gate":gate,
        "method_note":(
            "Walk-forward event validation. Each signal uses past bars only. Up to four modeled cascade conversion levels must be touched "
            "in sequence; after each touch, the touch bar is excluded and price must move at least 0.20 ATR in the predicted next direction. "
            "Parameters are trained globally across 1m/5m/15m/30m, finalists are selected on validation, and only the later test segment "
            "decides whether auto-apply is allowed. Hidden real stop orders are not observable, so this validates inferred stop/TP conversion "
            "geometry rather than claiming access to broker stop books."
        ),
    }


def compact_rows(result: dict[str,Any], tuned: bool=True) -> list[dict[str,Any]]:
    key="tuned_test" if tuned else "baseline_test"
    out=[]
    for tf,m in (result.get(key,{}) or {}).items():
        out.append({
            "timeframe":tf,"signals":int(m.get("signals",0)),
            "conversion_points":int(m.get("modeled_conversion_points",0)),
            "touch_rate_pct":round(100*float(m.get("level_touch_rate",0)),1),
            "direction_accuracy_pct":round(100*float(m.get("direction_accuracy",0)),1),
            "full_path_pct":round(100*float(m.get("full_path_rate",0)),1),
            "reversal_precision_proxy_pct":round(100*float(m.get("reversal_precision_proxy",0)),1),
        })
    return out


if __name__=="__main__":
    import json
    result=run_xauusd_cascade_backtest()
    print(json.dumps(result,indent=2,default=str))
