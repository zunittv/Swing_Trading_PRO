from __future__ import annotations

import math
from typing import Any


AUTO_LEVEL_FRACTIONS = [0.00, 0.33, 0.66, 0.83, 1.00]
MANUAL_LEVEL_FRACTIONS = [0.00, 0.33, 0.66, 1.00]
MANUAL_LEVEL_WEIGHTS = [15.0, 20.0, 45.0, 20.0]

# Exit-risk profiles. "Low" means lower risk of failing to exit the position:
# more shares are sold earlier. "High" leaves more shares for upper prices.
AUTO_WEIGHTS = {
    "NO_BREAKOUT": {
        "LOW":    [28.0, 23.0, 30.0, 13.0, 6.0],
        "MEDIUM": [17.0, 20.0, 34.0, 18.0, 11.0],
        "HIGH":   [9.0, 14.0, 32.0, 24.0, 21.0],
    },
    "BREAKOUT": {
        "LOW":    [20.0, 20.0, 30.0, 18.0, 12.0],
        "MEDIUM": [11.0, 17.0, 34.0, 22.0, 16.0],
        "HIGH":   [5.0, 9.0, 31.0, 28.0, 27.0],
    },
}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        x=float(value)
        if math.isfinite(x):
            return x
    except Exception:
        pass
    return float(default)


def _zone_strength(row: dict | None) -> float:
    row=row or {}
    return max(0.0,min(100.0,_num(row.get("strength"),_num(row.get("volume_strength"),50.0))))


def _merge_candidate_levels(rows: list[dict], tolerance: float) -> list[dict]:
    valid=[dict(x) for x in rows if _num(x.get("price"),0)>0]
    valid.sort(key=lambda x:_num(x.get("price")))
    out=[]
    tol=max(float(tolerance),1e-8)
    for row in valid:
        price=_num(row.get("price"))
        if not out or abs(price-_num(out[-1].get("price"))) > tol:
            row["sources"]=[str(row.get("source",""))]
            out.append(row)
        else:
            old=out[-1]
            ow=max(_num(old.get("strength"),1),1e-9)
            nw=max(_num(row.get("strength"),1),1e-9)
            old["price"]=(old["price"]*ow+price*nw)/(ow+nw)
            old["strength"]=max(_num(old.get("strength")), _num(row.get("strength")))
            old["sources"].append(str(row.get("source","")))
            if _num(row.get("priority"),0)>_num(old.get("priority"),0):
                old["priority"]=row.get("priority")
                old["source"]=row.get("source")
    return out


def _pressure_exit_candidates(result: dict) -> list[dict]:
    spot=_num(result.get("spot"))
    atr=max(_num(result.get("atr14"),spot*0.01),spot*0.0025,0.01)
    rows=[]

    def add(price, source, strength=50.0, priority=50):
        p=_num(price)
        if p>spot*0.995:
            rows.append({
                "price":p, "source":str(source),
                "strength":max(1.0,min(100.0,float(strength))),
                "priority":int(priority),
            })

    for i,z in enumerate(result.get("supply_zones",[]) or []):
        s=_zone_strength(z)
        add(z.get("low"), f"Supply {i+1} low", s*0.90, 85)
        add(z.get("center"), f"Supply {i+1} center", s, 95)
        add(z.get("high"), f"Supply {i+1} high", s*0.94, 90)

    lp=result.get("long_plan") or {}
    add(lp.get("nearest_obstacle"), "LONG nearest obstacle", 82, 96)
    add(lp.get("target_1_5r"), "LONG 1.5R", 72, 78)
    add(lp.get("target_2r"), "LONG 2R", 78, 82)

    hp=result.get("recent_high_positioning") or {}
    add(hp.get("recent_high"), "Recent high", 80, 92)
    add(hp.get("estimated_high_buyers_tp_1_5r"), "High buyers 1.5R TP", 72, 74)
    add(hp.get("estimated_high_buyers_tp_2r"), "High buyers 2R TP", 78, 78)
    add(hp.get("estimated_high_shorts_stop"), "High shorts stop / squeeze", 86, 94)

    for i,c in enumerate(result.get("upside_clusters",[]) or []):
        buy=_num(c.get("buy_pressure"))
        sell=_num(c.get("sell_pressure"))
        weight=max(_num(c.get("weighted_strength")),buy+sell,_num(c.get("stack_count"),1)*15)
        strength=max(45.0,min(100.0,45.0+weight*0.35))
        effect=str(c.get("effect") or "Pressure stack")
        add(c.get("price"), f"Upside stack {i+1} · {effect}", strength, 97)

    g=result.get("gex_context") or {}
    if g.get("available"):
        add(g.get("call_wall"), "GEX call wall", 72, 76)
        add(g.get("gamma_magnet"), "GEX gamma magnet", 64, 64)
        add(g.get("zero_gamma_spot"), "GEX zero-gamma", 58, 58)

    # Always keep a fallback above spot.
    add(spot+0.75*atr, "ATR fallback 0.75", 35, 30)
    add(spot+1.50*atr, "ATR fallback 1.50", 30, 25)
    add(spot+2.25*atr, "ATR fallback 2.25", 25, 20)

    return _merge_candidate_levels(rows,max(0.01,spot*0.0005))


def _nearest_major_resistance(result: dict, candidates: list[dict]) -> dict:
    spot=_num(result.get("spot"))
    atr=max(_num(result.get("atr14"),spot*0.01),spot*0.0025,0.01)
    above=[x for x in candidates if _num(x.get("price"))>spot+max(0.01,0.05*atr)]
    if not above:
        return {"price":spot+atr,"source":"ATR resistance fallback","strength":25.0,"priority":20}
    max_score=max(_num(x.get("strength"))+0.15*_num(x.get("priority")) for x in above)
    strong=[
        x for x in above
        if _num(x.get("strength"))+0.15*_num(x.get("priority")) >= max_score*0.60
    ]
    return min(strong,key=lambda x:_num(x.get("price")))


def _breakout_targets(result: dict, candidates: list[dict], resistance: dict) -> dict[str,float]:
    spot=_num(result.get("spot"))
    atr=max(_num(result.get("atr14"),spot*0.01),spot*0.0025,0.01)
    r=_num(resistance.get("price"),spot+atr)
    max_credible=r+3.5*atr
    above=sorted(
        [
            x for x in candidates
            if _num(x.get("price"))>r+max(0.01,0.08*atr)
            and _num(x.get("price"))<=max_credible
        ],
        key=lambda x:_num(x.get("price"))
    )

    def pick(index:int, fallback_mult:float)->float:
        if above:
            idx=max(0,min(len(above)-1,index))
            return max(r,_num(above[idx].get("price")))
        return r+fallback_mult*atr

    low=pick(0,0.75)
    medium=pick(len(above)//2 if above else 0,1.35)
    high=pick(len(above)-1 if above else 0,2.10)
    low=max(low,r+0.35*atr)
    medium=max(medium,low+0.25*atr)
    high=max(high,medium+0.25*atr)
    return {"LOW":low,"MEDIUM":medium,"HIGH":high}


def _profile_range(
    result: dict,
    scenario: str,
    risk: str,
    resistance: dict,
    breakout_targets: dict[str,float],
) -> tuple[float,float]:
    spot=_num(result.get("spot"))
    atr=max(_num(result.get("atr14"),spot*0.01),spot*0.0025,0.01)
    r=max(_num(resistance.get("price"),spot+atr),spot+0.15*atr)
    scenario=str(scenario).upper()
    risk=str(risk).upper()

    if scenario=="NO_BREAKOUT":
        # Do not assume price clears the nearest meaningful resistance. Higher-risk
        # profiles simply defer more of the exit until later inside that range.
        high=max(r,spot+0.40*atr)
        start_frac={"LOW":0.00,"MEDIUM":0.14,"HIGH":0.28}[risk]
        low=spot+start_frac*(high-spot)
        return low,high

    upper=max(_num(breakout_targets.get(risk)),r+0.40*atr)
    start_frac={"LOW":0.00,"MEDIUM":0.10,"HIGH":0.24}[risk]
    low=spot+start_frac*max(r-spot,0.0)
    return low,upper


def _ensure_66_heaviest(weights: list[float]) -> list[float]:
    w=[max(0.0,float(x)) for x in weights]
    if not w:
        return w
    idx=2 if len(w)>2 else len(w)-1
    largest_other=max([x for i,x in enumerate(w) if i!=idx],default=0.0)
    if w[idx]<=largest_other:
        need=largest_other+1.0-w[idx]
        donors=sorted([i for i in range(len(w)) if i!=idx],key=lambda i:w[i],reverse=True)
        for i in donors:
            take=min(max(0.0,w[i]-1.0),need)
            w[i]-=take
            w[idx]+=take
            need-=take
            if need<=1e-9:
                break
    total=sum(w)
    if total<=0:
        return [100/len(w)]*len(w)
    return [x/total*100.0 for x in w]


def _adjust_auto_weights(base: list[float], pressure_score: float, scenario: str, risk: str) -> list[float]:
    w=[float(x) for x in base]
    # Bullish pressure + breakout can justify leaving a little more for later exits.
    # Bearish pressure pulls allocation earlier. The shift is deliberately small so
    # the explicit exit-risk profile remains the dominant control.
    shift=max(-4.0,min(4.0,float(pressure_score)/25.0))
    if str(scenario).upper()=="NO_BREAKOUT":
        shift*=0.55
    if str(risk).upper()=="LOW":
        shift*=0.65
    elif str(risk).upper()=="HIGH":
        shift*=1.15

    if shift>0:
        take=min(w[0]-1.0,shift*0.55)
        if take>0:
            w[0]-=take; w[4]+=take
        take=min(w[1]-1.0,shift*0.45)
        if take>0:
            w[1]-=take; w[3]+=take
    elif shift<0:
        s=abs(shift)
        take=min(w[4]-1.0,s*0.55)
        if take>0:
            w[4]-=take; w[0]+=take
        take=min(w[3]-1.0,s*0.45)
        if take>0:
            w[3]-=take; w[1]+=take

    return _ensure_66_heaviest(w)


def _allocate_shares(total_shares: float, percentages: list[float]) -> list[float]:
    total=max(0.0,float(total_shares))
    if total<=0:
        return [0.0 for _ in percentages]
    p=[max(0.0,float(x)) for x in percentages]
    s=sum(p)
    if s<=0:
        return [0.0 for _ in p]
    p=[x/s for x in p]

    integer_position=abs(total-round(total))<1e-8
    if integer_position:
        total_i=int(round(total))
        raw=[total_i*x for x in p]
        alloc=[math.floor(x) for x in raw]
        remainder=total_i-sum(alloc)
        # Fractional remainder first; 66% line wins ties.
        order=sorted(
            range(len(raw)),
            key=lambda i:((raw[i]-alloc[i]), 1 if i==2 else 0),
            reverse=True,
        )
        for i in order[:remainder]:
            alloc[i]+=1
        return [float(x) for x in alloc]

    alloc=[round(total*x,4) for x in p]
    diff=round(total-sum(alloc),4)
    if alloc:
        idx=2 if len(alloc)>2 else len(alloc)-1
        alloc[idx]=round(alloc[idx]+diff,4)
    return alloc


def _nearest_source(price: float, candidates: list[dict]) -> str:
    if not candidates:
        return "Range geometry"
    row=min(candidates,key=lambda x:abs(_num(x.get("price"))-float(price)))
    return str(row.get("source") or "Pressure structure")


def _plan_rows(
    shares: float,
    low: float,
    high: float,
    percentages: list[float],
    fractions: list[float],
    candidates: list[dict],
) -> list[dict]:
    low=float(min(low,high)); high=float(max(low,high))
    pct=_ensure_66_heaviest(percentages) if len(percentages)>=3 else list(percentages)
    allocations=_allocate_shares(shares,pct)
    rows=[]
    for i,(frac,p,qty) in enumerate(zip(fractions,pct,allocations)):
        price=low+(high-low)*float(frac)
        rows.append({
            "level":i+1,
            "range_position_pct":round(float(frac)*100,1),
            "price":round(price,4),
            "sell_pct":round(p,2),
            "shares":qty,
            "proceeds":round(qty*price,2),
            "reference":_nearest_source(price,candidates),
            "is_66_line":abs(float(frac)-0.66)<1e-9,
        })
    return rows


def _plan_summary(
    rows: list[dict],
    total_shares: float,
    avg_cost: float | None,
    range_low: float,
    range_high: float,
) -> dict:
    sold=sum(_num(x.get("shares")) for x in rows)
    proceeds=sum(_num(x.get("proceeds")) for x in rows)
    avg=proceeds/sold if sold>0 else None
    cost=None if avg_cost is None or _num(avg_cost)<=0 else _num(avg_cost)
    pnl=None if cost is None or avg is None else (avg-cost)*sold
    pnl_pct=None if cost is None or avg is None else (avg/cost-1.0)*100.0
    return {
        "range_low":round(float(range_low),4),
        "range_high":round(float(range_high),4),
        "range_66":round(float(range_low)+(float(range_high)-float(range_low))*0.66,4),
        "shares_scheduled":round(sold,4),
        "shares_total":round(float(total_shares),4),
        "proceeds":round(proceeds,2),
        "average_exit_price":None if avg is None else round(avg,4),
        "estimated_pnl":None if pnl is None else round(pnl,2),
        "estimated_pnl_pct":None if pnl_pct is None else round(pnl_pct,2),
    }


def build_auto_exit_suite(
    pressure_result: dict,
    total_shares: float,
    average_cost: float | None = None,
) -> dict:
    """Generate Low / Medium / High exit-risk plans for breakout and no-breakout.

    Low exit risk = secure more shares earlier.
    High exit risk = leave more shares for later/upper prices.
    """
    result=pressure_result or {}
    if not result.get("available"):
        return {"available":False,"reason":result.get("reason","Volume Pressure result unavailable.")}
    shares=float(total_shares or 0)
    if shares<=0:
        return {"available":False,"reason":"Shares must be greater than zero."}

    spot=_num(result.get("spot"))
    if spot<=0:
        return {"available":False,"reason":"Current price is unavailable."}

    candidates=_pressure_exit_candidates(result)
    resistance=_nearest_major_resistance(result,candidates)
    breakout_targets=_breakout_targets(result,candidates,resistance)
    pressure_score=_num(result.get("pressure_score"))

    scenarios={}
    for scenario in ("NO_BREAKOUT","BREAKOUT"):
        plans={}
        for risk in ("LOW","MEDIUM","HIGH"):
            low,high=_profile_range(result,scenario,risk,resistance,breakout_targets)
            base=AUTO_WEIGHTS[scenario][risk]
            weights=_adjust_auto_weights(base,pressure_score,scenario,risk)
            rows=_plan_rows(shares,low,high,weights,AUTO_LEVEL_FRACTIONS,candidates)
            summary=_plan_summary(rows,shares,average_cost,low,high)
            plans[risk]={
                "risk":risk,
                "risk_label":{
                    "LOW":"Low exit risk",
                    "MEDIUM":"Medium exit risk",
                    "HIGH":"High exit risk",
                }[risk],
                "scenario":scenario,
                "rows":rows,
                "summary":summary,
                "allocation_pct":[round(x,2) for x in weights],
                "explanation":{
                    "LOW":"Prioritizes completing the exit. More shares are sold near current/early levels; fewer depend on the top of the range.",
                    "MEDIUM":"Balances early execution with a larger upper-range allocation.",
                    "HIGH":"Accepts more unfilled-exit risk by deferring more shares toward the upper part of the range.",
                }[risk],
            }
        scenarios[scenario]=plans

    demand=result.get("demand_zones",[]) or []
    downside_reference=None
    if demand:
        downside_reference=_num(demand[0].get("center"),0) or None
    lp=result.get("long_plan") or {}
    if _num(lp.get("stop"))>0:
        downside_reference=_num(lp.get("stop"))

    return {
        "available":True,
        "ticker":result.get("ticker"),
        "spot":round(spot,4),
        "atr14":result.get("atr14"),
        "pressure_score":result.get("pressure_score"),
        "pressure_bias":result.get("bias"),
        "confidence":result.get("confidence"),
        "nearest_major_resistance":{
            **resistance,
            "price":round(_num(resistance.get("price")),4),
        },
        "downside_reference":None if downside_reference is None else round(downside_reference,4),
        "candidates":candidates,
        "breakout_targets":{k:round(v,4) for k,v in breakout_targets.items()},
        "scenarios":scenarios,
        "method_note":(
            "Exit levels are scenario plans derived from the app's Volume Pressure estimates, not predictions or guaranteed fills. "
            "No-breakout plans finish at/below the nearest meaningful resistance. Breakout plans allow upper extensions using supply, "
            "stop/TP stacks, 1.5R/2R structure, recent-high positioning and optional GEX. Low/Medium/High refer to exit-execution risk, "
            "not the riskiness of the stock. The 66% point of every range is intentionally the single heaviest sell level."
        ),
    }


def build_manual_exit_plan(
    total_shares: float,
    ranges: list[dict],
    average_cost: float | None = None,
    normalize_to_100: bool = True,
) -> dict:
    shares=float(total_shares or 0)
    if shares<=0:
        return {"available":False,"reason":"Shares must be greater than zero."}

    cleaned=[]
    for i,row in enumerate(ranges or [],1):
        low=_num(row.get("low"))
        high=_num(row.get("high"))
        pct=max(0.0,_num(row.get("percent")))
        if low<=0 or high<=0 or pct<=0:
            continue
        if high<low:
            low,high=high,low
        cleaned.append({
            "range":i,
            "label":str(row.get("label") or f"Range {i}"),
            "low":low,"high":high,"percent":pct,
        })
    if not cleaned:
        return {"available":False,"reason":"Enter at least one valid manual range and share percentage."}

    entered_pct=sum(x["percent"] for x in cleaned)
    if entered_pct<=0:
        return {"available":False,"reason":"Manual range percentages must be greater than zero."}
    if not normalize_to_100 and entered_pct>100.0001:
        return {"available":False,"reason":"Manual range percentages exceed 100%."}

    scale=100.0/entered_pct if normalize_to_100 else 1.0
    level_rows=[]
    global_pct=[]
    metadata=[]
    for band in cleaned:
        band_pct=band["percent"]*scale
        for frac,local_weight in zip(MANUAL_LEVEL_FRACTIONS,MANUAL_LEVEL_WEIGHTS):
            pct=band_pct*local_weight/100.0
            price=band["low"]+(band["high"]-band["low"])*frac
            metadata.append((band,frac,price,pct))
            global_pct.append(pct)

    # Allocate shares across every band/level as one portfolio so the exact total
    # is preserved. Each band's 66% line receives 45% of that band's allocation.
    scheduled_target=shares if normalize_to_100 else shares*min(100.0,entered_pct)/100.0
    allocations=_allocate_shares(scheduled_target,global_pct)
    for (band,frac,price,pct),qty in zip(metadata,allocations):
        level_rows.append({
            "range":band["range"],"range_label":band["label"],
            "range_low":round(band["low"],4),"range_high":round(band["high"],4),
            "range_position_pct":round(frac*100,1),
            "price":round(price,4),
            "sell_pct":round(pct,2),
            "shares":qty,
            "proceeds":round(qty*price,2),
            "is_66_line":abs(frac-0.66)<1e-9,
        })

    sold=sum(_num(x.get("shares")) for x in level_rows)
    proceeds=sum(_num(x.get("proceeds")) for x in level_rows)
    avg=proceeds/sold if sold>0 else None
    cost=None if average_cost is None or _num(average_cost)<=0 else _num(average_cost)
    pnl=None if cost is None or avg is None else (avg-cost)*sold
    pnl_pct=None if cost is None or avg is None else (avg/cost-1.0)*100

    return {
        "available":True,
        "normalize_to_100":bool(normalize_to_100),
        "entered_range_pct":round(entered_pct,2),
        "effective_scheduled_pct":round(min(100.0,entered_pct*scale),2),
        "rows":level_rows,
        "shares_total":round(shares,4),
        "shares_scheduled":round(sold,4),
        "shares_unscheduled":round(max(0.0,shares-sold),4),
        "proceeds":round(proceeds,2),
        "average_exit_price":None if avg is None else round(avg,4),
        "estimated_pnl":None if pnl is None else round(pnl,2),
        "estimated_pnl_pct":None if pnl_pct is None else round(pnl_pct,2),
        "method_note":(
            "Each manual range distributes its assigned shares at 0%, 33%, 66% and 100% of the range using 15% / 20% / 45% / 20%. "
            "The 66% line is therefore the heaviest sell level inside every manual range. With Normalize enabled, entered range percentages "
            "are treated as relative weights and scaled to exit 100% of shares."
        ),
    }
