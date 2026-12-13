from __future__ import annotations

import sys, types
sys.modules.setdefault("yfinance", types.ModuleType("yfinance"))

import numpy as np
import pandas as pd
import volume_positioning as vp

from volume_positioning import analyze_volume_positioning_from_frames, _zones, normalize_pressure_zone, summarize_zone_context, simulate_stack_conversion_cascade, autofill_stack_cascade_standard, CASCADE_STANDARD_RISK_LADDER


def run():
    idx = pd.date_range("2026-08-17 09:30", periods=220, freq="15min", tz="America/New_York")
    base = np.linspace(96, 103, len(idx)) + np.sin(np.arange(len(idx))/7) * 1.2
    open_ = base + np.sin(np.arange(len(idx))/5) * 0.15
    close = base + np.sin(np.arange(len(idx))/4) * 0.25
    high = np.maximum(open_, close) + 0.35
    low = np.minimum(open_, close) - 0.35
    volume = 120000 + 50000*(1 + np.sin(np.arange(len(idx))/8))
    volume += np.where((close > 98.5) & (close < 100.5), 90000, 0)
    volume += np.where(close > 102, 110000, 0)
    intraday = pd.DataFrame({"Open":open_,"High":high,"Low":low,"Close":close,"Volume":volume}, index=idx)

    didx = pd.date_range("2026-02-01", periods=150, freq="B")
    dclose = np.linspace(82, 103, 150) + np.sin(np.arange(150)/6) * 2
    daily = pd.DataFrame({"Open":dclose-.3,"High":dclose+1,"Low":dclose-1,"Close":dclose,"Volume":2_000_000}, index=didx)

    gex = {
        "available": True, "regime": "NEGATIVE GEX", "call_wall":105.0,
        "put_wall":98.0, "gamma_magnet":102.5, "zero_gamma_spot":101.2,
        "method_note":"synthetic self-test",
    }
    r = analyze_volume_positioning_from_frames("TEST", intraday, daily, current_price=102.4, gex=gex, config={"volume_pressure_bins":28})
    assert r["available"] is True
    lp, sp = r["long_plan"], r["short_plan"]
    assert lp["stop"] < lp["reference_entry"] < lp["target_1_5r"] < lp["target_2r"]
    assert sp["target_2r"] < sp["target_1_5r"] < sp["reference_entry"] < sp["stop"]
    assert r["simulation"]["gex_volatility_factor"] > 1.0
    assert r["pressure_clusters"]
    assert "estimated_high_shorts_stop" in r["recent_high_positioning"]
    assert r.get("zone_schema_version") == 2
    for side_key in ("demand_zones", "supply_zones"):
        for zone in r.get(side_key, []):
            assert "strength" in zone, (side_key, zone)
            assert "volume_strength" in zone
            assert "side" in zone and "zone_source" in zone
            assert 0 <= float(zone["strength"]) <= 100

    # Regression for the original KeyError('strength'): make every peak strongly BUY
    # imbalanced so the normal SUPPLY filter is empty and the fallback path is required.
    fallback_profile = [
        {"low":99.0,"high":99.5,"center":99.25,"weighted_volume":90.0,"raw_volume":90,
         "estimated_buy_volume":85.0,"estimated_sell_volume":5.0,"estimated_buy_pct":94.4,"estimated_sell_pct":5.6,
         "imbalance_pct":88.8,"volume_strength":75.0},
        {"low":100.0,"high":100.5,"center":100.25,"weighted_volume":120.0,"raw_volume":120,
         "estimated_buy_volume":112.0,"estimated_sell_volume":8.0,"estimated_buy_pct":93.3,"estimated_sell_pct":6.7,
         "imbalance_pct":86.6,"volume_strength":100.0},
        {"low":101.0,"high":101.5,"center":101.25,"weighted_volume":95.0,"raw_volume":95,
         "estimated_buy_volume":89.0,"estimated_sell_volume":6.0,"estimated_buy_pct":93.7,"estimated_sell_pct":6.3,
         "imbalance_pct":87.4,"volume_strength":79.0},
    ]
    dz, sz = _zones(fallback_profile, 100.0)
    assert sz, "supply fallback should exist"
    assert all("strength" in z for z in sz), sz
    assert all(z.get("zone_source") == "FALLBACK_NEAREST" for z in sz), sz
    assert all(z.get("schema_version") == 2 for z in sz), sz
    ctx = summarize_zone_context({"available":True,"ticker":"TEST","spot":100.0,"interval":"15m","demand_zones":dz,"supply_zones":sz})
    assert "demand_strength" in ctx and "supply_strength" in ctx

    # V50 path-aware cascade: unresolved cohorts remain active, so a later move
    # can hit their new stops or 2R targets. More than five stages are allowed.
    cascade = simulate_stack_conversion_cascade(
        anchor_price=100.0,
        anchor_kind="DOWNSIDE FLUSH",
        stages=[
            {"side":"SHORT","risk_values":[0.03,0.15,0.30],"risk_mode":"ABSOLUTE"},
            {"side":"LONG","risk_values":[0.03,0.15,0.30],"risk_mode":"ABSOLUTE"},
            {"side":"SHORT","risk_values":[0.03,0.15,0.30],"risk_mode":"ABSOLUTE"},
            {"side":"LONG","risk_values":[0.03,0.15,0.30],"risk_mode":"ABSOLUTE"},
            {"side":"SHORT","risk_values":[0.03,0.15,0.30],"risk_mode":"ABSOLUTE"},
            {"side":"LONG","risk_values":[0.03,0.15,0.30],"risk_mode":"ABSOLUTE"},
            {"side":"SHORT","risk_values":[0.03,0.15,0.30],"risk_mode":"ABSOLUTE"},
            {"side":"LONG","risk_values":[0.03,0.15,0.30],"risk_mode":"ABSOLUTE"},
        ],
        merge_tolerance=0.01,
        rr_multiple=2.0,
        reversal_threshold=0.60,
    )
    assert cascade["available"] is True
    assert cascade["requested_stage_count"] == 8
    assert cascade["stage_count"] == 8
    assert len(cascade["simulated_candles"]) == 8
    assert any(c["color"]=="RED" for c in cascade["simulated_candles"])
    assert any(c["color"]=="GREEN" for c in cascade["simulated_candles"])
    assert any("WICK" in c["wick_reason"] for c in cascade["simulated_candles"])
    assert any(int(s["stop_hits"]) > 0 for s in cascade["stages"]), cascade["stages"]
    assert any(int(s["tp_hits"]) > 0 for s in cascade["stages"])
    assert cascade["resolved_conversion_points"]
    assert cascade["overall_buy_clusters"] and cascade["overall_sell_clusters"]
    assert cascade["active_cohorts_end"], "unresolved prior cohorts should remain active for later stop/TP tests"

    # V49/V50: weighted timeframe stop hit enters the earliest matching side and
    # its weight is divided across that stage's risk assumptions, not multiplied.
    weighted = simulate_stack_conversion_cascade(
        anchor_price=100.0,
        anchor_kind="TEST STACK",
        stages=[
            {"side":"SHORT","risk_values":[0.10,0.20],"risk_mode":"ABSOLUTE"},
            {"side":"LONG","risk_values":[0.10,0.20],"risk_mode":"ABSOLUTE"},
            {"side":"SHORT","risk_values":[0.10,0.20],"risk_mode":"ABSOLUTE"},
        ],
        merge_tolerance=0.01,
        rr_multiple=2.0,
        external_seeds=[{
            "price":101.0,"next_side":"LONG","conversion_flow":"BUY","weight":80.0,
            "scope":"MAJOR","timeframe":"4h","source":"Synthetic weighted short stop","trigger":"LIVE CROSS",
        }],
    )
    assert weighted["stages"][0]["entry_count"] == 1
    assert weighted["stages"][1]["entry_count"] == 2  # one path conversion + weighted 4h stop seed
    seeded=[c for c in weighted["cohorts"] if c.get("entry_source")=="Synthetic weighted short stop"]
    assert len(seeded)==2
    assert abs(sum(float(c.get("weight",0)) for c in seeded)-80.0) < 1e-6
    assert all(c.get("entry_timeframe")=="4h" for c in seeded)

    # Weighted stop-cross semantics.
    latest=pd.Series({"Low":98.5,"High":101.5,"Close":100.0})
    stops=[
        {"timeframe":"1m","scope":"MINOR","price":99.0,"conversion_flow":"SELL","next_side":"SHORT","source":"Long stop","weighted_strength":40.0},
        {"timeframe":"15m","scope":"MAJOR","price":101.0,"conversion_flow":"BUY","next_side":"LONG","source":"Short stop","weighted_strength":90.0},
    ]
    marked=vp._mark_stop_hits(stops,100.0,latest,100.0,100.0)
    assert marked[0]["bar_hit"] is True and marked[0]["conversion_flow"]=="SELL"
    assert marked[1]["bar_hit"] is True and marked[1]["conversion_flow"]=="BUY"
    clustered=vp._cluster_weighted_stops(marked,0.01)
    assert len(clustered)==2
    assert max(float(x["weighted_strength"]) for x in clustered)>=90.0

    # Stack falloff semantics: one weakens, one disappears, one is newly building.
    compared=vp._compare_stack_sets(
        [{"price":100.0,"weighted_strength":50.0,"effect":"BUY"},{"price":105.0,"weighted_strength":70.0,"effect":"SELL"}],
        [{"price":100.0,"weighted_strength":100.0,"effect":"BUY"},{"price":110.0,"weighted_strength":80.0,"effect":"SELL"}],
        0.05,
    )
    states={round(float(x["price"]),2):x["falloff_state"] for x in compared}
    assert states[100.0]=="FALLING OFF"
    assert states[105.0]=="NEW / BUILDING"
    assert states[110.0]=="FELL OFF / DISAPPEARED"

    # Full 1m -> 2m/10m/15m/1h/4h re-analysis using synthetic source frames.
    one_idx=pd.date_range("2026-09-07 00:00",periods=9000,freq="1min",tz="America/New_York")
    one_close=100+np.sin(np.arange(9000)/35.0)*1.4+np.arange(9000)*0.00015
    one=pd.DataFrame({
        "Open":one_close-0.03,
        "High":one_close+0.18,
        "Low":one_close-0.18,
        "Close":one_close,
        "Volume":150000+40000*(1+np.sin(np.arange(9000)/17.0)),
    },index=one_idx)
    old_loader=vp._download_stack_base_frames
    vp._download_stack_base_frames=lambda ticker,cache_seconds=25:(one.copy(),daily.copy())
    try:
        mtf=vp.analyze_multitimeframe_stack_conversions(
            "TEST",current_price=float(one_close[-1]),
            timeframes=["1m","2m","10m","15m","1h","4h"],recent_bars=180,bins=24,
            merge_tolerance=0.05,
        )
    finally:
        vp._download_stack_base_frames=old_loader
    assert mtf["available"] is True
    assert mtf["selected_timeframes"]==["1m","2m","10m","15m","1h","4h"]
    assert mtf["minor_timeframes"]==["1m","2m"]
    assert mtf["major_timeframes"]==["10m","15m","1h","4h"]
    assert len([x for x in mtf["timeframes"] if x.get("available")])==6
    assert mtf["weighted_stops"] and mtf["weighted_stop_clusters"]
    assert mtf["aggregate_clusters"]
    assert any(x.get("timeframe")=="4h" for x in mtf["weighted_stops"])

    # V51 Standard 33% Liquidity auto-fill. Use real-style recent candles and the
    # fixed dollar ladder; every selected risk must come from that ladder.
    auto = autofill_stack_cascade_standard(
        ticker="TEST",
        anchor_price=float(one_close[-1]),
        anchor_kind="DOWNSIDE FLUSH / SHORT-COVER STACK",
        stage_count=7,
        time_window_value=6,
        time_window_unit="Hours",
        time_half_life_value=1.5,
        max_risks_per_stage=4,
        base_frame=one.copy(),
        daily_frame=daily.copy(),
        bins=24,
    )
    assert auto["available"] is True
    assert len(auto["stage_specs"]) == 7
    assert [x["side"] for x in auto["stage_specs"][:4]] == ["SHORT","LONG","SHORT","LONG"]
    allowed={round(float(x),6) for x in CASCADE_STANDARD_RISK_LADDER}
    for spec in auto["stage_specs"]:
        assert spec["risk_values"]
        assert all(round(float(x),6) in allowed for x in spec["risk_values"])
        assert 1 <= len(spec["risk_values"]) <= 4
    assert [x["pct"] for x in auto["third_levels"]] == [33,66,100]
    assert auto["time_half_life_minutes"] < auto["time_window_minutes"]
    assert auto["major_reward_line"] > 0
    assert auto["stage_explanations"]
    print("V51 Standard 33% Liquidity cascade auto-fill regression: OK")
    # V53: incentive weighting around the 33% retrace and support/resistance stalls.
    retrace=93.3
    buy_stall={
        "aggregate_clusters":[{
            "price":retrace,"buy_weight":180.0,"sell_weight":35.0,
            "weighted_strength":215.0,"sources":["SHORT 2R cover","SHORT stop squeeze"],
        }],
        "weighted_stop_clusters":[{
            "price":retrace+0.02,"buy_weight":120.0,"sell_weight":10.0,
            "weighted_strength":130.0,"sources":["15m short stop","1h short stop"],
        }],
    }
    sell_stall={
        "aggregate_clusters":[{
            "price":retrace,"buy_weight":25.0,"sell_weight":190.0,
            "weighted_strength":215.0,"sources":["LONG TP","LONG stop"],
        }],
        "weighted_stop_clusters":[{
            "price":retrace-0.02,"buy_weight":10.0,"sell_weight":125.0,
            "weighted_strength":135.0,"sources":["15m long stop","1h long stop"],
        }],
    }
    ctx_buy=vp._cascade_incentive_context(
        retrace,"DOWN",100.0,90.0,retrace,buy_stall,0.5
    )
    ctx_sell=vp._cascade_incentive_context(
        retrace,"DOWN",100.0,90.0,retrace,sell_stall,0.5
    )
    assert ctx_buy["buy_incentive"] > ctx_buy["sell_incentive"]
    assert ctx_buy["stall_bias"]=="BUY STALL / SQUEEZE"
    assert ctx_sell["sell_incentive"] > ctx_buy["sell_incentive"]
    assert ctx_sell["stall_bias"]=="SELL STALL / FLUSH"

    # Strong LONG incentive should prefer upper-ladder risk more than the same
    # candidate under weak incentive. Strong SELL stall mirrors this for SHORT.
    common={
        "score":0.8,"third_pct":66,"retrace_33_proximity":1.0,
        "stall_strength":1.0,"stall_bias":"BUY STALL / SQUEEZE",
        "buy_share":0.85,"sell_share":0.15,
    }
    high_long={**common,"risk":0.75,"buy_incentive":0.95,"sell_incentive":0.10}
    low_long={**common,"risk":0.03,"buy_incentive":0.95,"sell_incentive":0.10}
    hs,hi,ht,_=vp._cascade_stage_incentive_score(
        high_long,"LONG","DOWN",2,list(CASCADE_STANDARD_RISK_LADDER),66
    )
    ls,li,lt,_=vp._cascade_stage_incentive_score(
        low_long,"LONG","DOWN",2,list(CASCADE_STANDARD_RISK_LADDER),66
    )
    assert hi > 0.8 and ht > 0.8
    assert hs > ls, (hs,ls)

    short_common={
        "score":0.8,"third_pct":66,"retrace_33_proximity":1.0,
        "stall_strength":1.0,"stall_bias":"SELL STALL / FLUSH",
        "buy_share":0.10,"sell_share":0.90,
    }
    high_short={**short_common,"risk":0.75,"buy_incentive":0.10,"sell_incentive":0.95}
    low_short={**short_common,"risk":0.03,"buy_incentive":0.10,"sell_incentive":0.95}
    hss,_,hst,_=vp._cascade_stage_incentive_score(
        high_short,"SHORT","DOWN",3,list(CASCADE_STANDARD_RISK_LADDER),66
    )
    lss,_,_,_=vp._cascade_stage_incentive_score(
        low_short,"SHORT","DOWN",3,list(CASCADE_STANDARD_RISK_LADDER),66
    )
    assert hst > 0.75
    assert hss > lss, (hss,lss)

    assert "retrace_33_price" in auto
    for spec in auto["stage_specs"]:
        assert "side_incentive_score" in spec
        assert "target_risk_ladder_pct" in spec
    print("V53 incentive-weighted 33% retrace / stall-risk regression: OK")


    print("V50 path-aware stack / active-stop / 1h-4h regression: OK")


if __name__ == "__main__":
    run()
