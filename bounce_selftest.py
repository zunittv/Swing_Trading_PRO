from bounce_ladder import analyze_bounce_ladder, analyze_bounce_cascade_profile


def run():
    r=analyze_bounce_ladder(100,120,118,first_direction="After big rise → first move down")
    assert r["available"]
    a=r["rr_1_5"]; b=r["rr_2_0"]
    assert abs(a["long_entry_threshold"]-108.0)<1e-9
    assert abs(a["short_entry_threshold"]-112.0)<1e-9
    assert abs(b["long_entry_threshold"]-(100+20/3))<1e-9
    assert abs(b["short_entry_threshold"]-(120-20/3))<1e-9
    assert a["start_status"]=="SHORT QUALIFIES"
    assert a["theoretical_bounces"]==12
    assert b["theoretical_bounces"]==10
    assert a["path"][0]["price"]==118
    assert a["path"][1]["price"]==100
    assert a["path"][2]["price"]==120
    assert a["final_active_width"] <= (120-100)*0.01
    assert b["final_active_width"] <= (120-100)*0.01

    profile={
        "stage_count":3,
        "merge_tolerance":0.01,
        "path_mode_label":"Start DOWN",
        "reversal_pct":60.0,
        "autofill_mode":"Manual",
        "stage_specs":[
            {"side":"SHORT","risk_values":[0.5,1.0],"risk_mode":"ABSOLUTE"},
            {"side":"LONG","risk_values":[0.5],"risk_mode":"ABSOLUTE"},
            {"side":"SHORT","risk_values":[0.5],"risk_mode":"ABSOLUTE"},
        ],
    }
    c=analyze_bounce_cascade_profile(100,120,110,profile,profile_name="Selftest")
    assert c["available"], c.get("reason")
    assert c["profile_name"]=="Selftest"
    assert c["path_mode"]=="DOWN"
    assert c["stage_count"]==3
    assert c["cascade"]["anchor_price"]==110
    assert c["cascade"]["stages"]
    assert c["path"][0]["price"]==110
    print("V56 Bounce Ladder + saved Volume Pressure cascade regression: OK")


if __name__=="__main__":
    run()
