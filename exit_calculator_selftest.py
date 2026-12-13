from exit_calculator import build_auto_exit_suite, build_manual_exit_plan

def run():
    pressure={
        "ticker":"TEST","available":True,"spot":100.0,"atr14":2.0,
        "pressure_score":35.0,"bias":"LONG","confidence":78.0,
        "supply_zones":[
            {"low":103.5,"center":104.0,"high":104.5,"strength":82.0},
            {"low":108.0,"center":108.5,"high":109.0,"strength":70.0},
        ],
        "demand_zones":[{"low":96.0,"center":97.0,"high":98.0,"strength":76.0}],
        "long_plan":{
            "stop":96.5,"target_1_5r":106.0,"target_2r":109.0,
            "nearest_obstacle":104.0,
        },
        "recent_high_positioning":{
            "recent_high":105.0,
            "estimated_high_buyers_tp_1_5r":106.5,
            "estimated_high_buyers_tp_2r":108.0,
            "estimated_high_shorts_stop":105.5,
        },
        "upside_clusters":[
            {"price":104.2,"buy_pressure":90,"sell_pressure":20,"stack_count":3,"effect":"BUY / SQUEEZE"},
            {"price":107.5,"buy_pressure":75,"sell_pressure":25,"stack_count":2,"effect":"BUY / SQUEEZE"},
        ],
        "gex_context":{"available":True,"call_wall":110.0,"gamma_magnet":106.0,"zero_gamma_spot":102.5},
    }

    suite=build_auto_exit_suite(pressure,100,95.0)
    assert suite["available"] is True
    assert set(suite["scenarios"])=={"NO_BREAKOUT","BREAKOUT"}
    for scenario,plans in suite["scenarios"].items():
        for risk in ("LOW","MEDIUM","HIGH"):
            plan=plans[risk]
            rows=plan["rows"]
            assert len(rows)==5
            assert abs(sum(float(x["sell_pct"]) for x in rows)-100.0)<0.2
            assert abs(sum(float(x["shares"]) for x in rows)-100.0)<1e-9
            # 66% line must be the heaviest allocation.
            line66=next(x for x in rows if x["is_66_line"])
            assert line66["sell_pct"]==max(x["sell_pct"] for x in rows)
            assert plan["summary"]["average_exit_price"]>0
        if scenario=="NO_BREAKOUT":
            highs=[plans[r]["summary"]["range_high"] for r in ("LOW","MEDIUM","HIGH")]
            assert max(highs)-min(highs)<1e-8
        else:
            assert plans["HIGH"]["summary"]["range_high"]>=plans["MEDIUM"]["summary"]["range_high"]>=plans["LOW"]["summary"]["range_high"]

    manual=build_manual_exit_plan(
        123,
        [
            {"low":101,"high":104,"percent":60,"label":"First range"},
            {"low":104,"high":108,"percent":40,"label":"Second range"},
        ],
        average_cost=95,
        normalize_to_100=True,
    )
    assert manual["available"] is True
    assert abs(manual["shares_scheduled"]-123)<1e-9
    for band in (1,2):
        rows=[x for x in manual["rows"] if x["range"]==band]
        line66=next(x for x in rows if x["is_66_line"])
        assert line66["sell_pct"]==max(x["sell_pct"] for x in rows)
    assert manual["average_exit_price"]>101

    partial=build_manual_exit_plan(
        100,[{"low":101,"high":105,"percent":50}],normalize_to_100=False
    )
    assert partial["available"] is True
    assert abs(partial["shares_scheduled"]-50)<1e-9
    assert abs(partial["shares_unscheduled"]-50)<1e-9
    print("V52 EXIT Calculator auto/manual allocation regression: OK")

if __name__=="__main__":
    run()
