from __future__ import annotations

import pandas as pd
import sys, types
sys.modules.setdefault("yfinance", types.ModuleType("yfinance"))
from volume_candle_profile import analyze_frame, _stop_and_target_band, _select_major_short_plan


def build_frames():
    idx = pd.date_range("2026-09-01 09:30", periods=8, freq="15min", tz="America/New_York")
    # Heavy green volume centered higher, heavy red volume centered lower.
    frame = pd.DataFrame({
        "Open":   [1.02,1.06,1.26,1.28,1.11,1.08,1.29,1.31],
        "High":   [1.08,1.12,1.34,1.36,1.16,1.13,1.37,1.38],
        "Low":    [0.99,1.01,1.23,1.25,1.04,1.02,1.25,1.27],
        "Close":  [1.05,1.03,1.31,1.34,1.07,1.05,1.35,1.36],
        "Volume": [90e6,110e6,120e6,130e6,25e6,20e6,35e6,40e6],
    }, index=idx)
    sidx = pd.date_range("2026-08-25", periods=30, freq="1h", tz="America/New_York")
    struct = pd.DataFrame({
        "Open": [1.0+i*0.005 for i in range(30)],
        "High": [1.05+i*0.005 for i in range(30)],
        "Low": [0.95+i*0.005 for i in range(30)],
        "Close": [1.02+i*0.005 for i in range(30)],
        "Volume": [1e6]*30,
    }, index=sidx)
    struct.loc[sidx[5], ["Low","Close"]] = [0.90,0.96]
    struct.loc[sidx[10], ["Low","Close"]] = [1.00,1.04]
    struct.loc[sidx[15], ["High","Close"]] = [1.31,1.27]
    struct.loc[sidx[20], ["Low","Close"]] = [1.07,1.10]
    struct.loc[sidx[24], ["High","Close"]] = [1.45,1.38]
    struct.loc[sidx[27], ["High","Close"]] = [1.36,1.32]
    return frame, struct


def main():
    frame, struct = build_frames()
    r = analyze_frame(frame, "15m", 120, struct, "1h", current_price=1.10, bins=24)
    assert r["green_total_volume"] > r["red_total_volume"]
    assert 1.20 < r["green_profile"]["weighted_average"] < 1.38
    assert 0.98 < r["red_profile"]["weighted_average"] < 1.15
    assert r["green_profile"]["range_low"] > r["red_profile"]["range_low"]
    long = r["rr2"]["long"]
    short = r["rr2"]["short"]
    assert long["stop"] < long["max_entry_for_2r"] < long["target"]
    assert short["target"] < short["min_entry_for_2r"] < short["stop"]

    pos = r["positioning_2r"]
    assert r["green_high_volume_nodes"], "green nodes missing"
    assert r["red_high_volume_nodes"], "red nodes missing"
    for node in r["green_high_volume_nodes"] + r["red_high_volume_nodes"]:
        assert "strength" in node and 0 <= float(node["strength"]) <= 100
        assert node.get("schema_version") == 2
    assert pos["nodes"], "positioning nodes missing"

    long_rows = [x for x in pos["nodes"] if x["side"] == "LONG"]
    short_rows = [x for x in pos["nodes"] if x["side"] == "SHORT"]
    assert long_rows and short_rows

    # At least one structural 2R plan should be available for both sides.
    lp = next((x["minor_plan"] or x["major_plan"] for x in long_rows if (x["minor_plan"] or x["major_plan"])), None)
    sp = next((x["minor_plan"] or x["major_plan"] for x in short_rows if (x["minor_plan"] or x["major_plan"])), None)
    assert lp is not None and sp is not None
    assert lp["stop_range_high"] < max(x["entry_range_low"] for x in long_rows)
    assert sp["stop_range_low"] > min(x["entry_range_high"] for x in short_rows)
    assert lp["target_2r_range_low"] > lp["stop_range_high"]
    assert sp["target_2r_range_high"] < sp["stop_range_low"]

    assert pos["order_bands"], "estimated stop/TP bands missing"
    assert any(x["order_type"] == "STOP" for x in pos["order_bands"])
    assert any(x["order_type"] == "TAKE PROFIT" for x in pos["order_bands"])
    assert pos["stacked_order_clusters"], "stacked order clusters missing"

    # V47: short 2R targets must never be negative.
    impossible = _stop_and_target_band(
        "SHORT", 100.0, 101.0,
        {"kind":"TEST RESISTANCE","level":200.0,"rejection_close":198.0,"timestamp":"2026-09-01T10:00:00-04:00"},
        0.25,
    )
    assert impossible is not None
    assert impossible["valid_2r"] is False
    assert impossible["target_2r_range_low"] is None
    assert impossible["target_2r_range_high"] is None
    assert impossible["raw_target_2r_range_high"] < 0

    # V47: choose a logical previous major run-up resistance whose entire 2R band
    # remains above the closest major support turnaround.
    structure = {
        "major_support": {"kind":"MAJOR SUPPORT","level":80.0,"rejection_close":82.0,"timestamp":"2026-08-20T10:00:00-04:00"},
        "major_resistance": {"kind":"MAJOR RESISTANCE","level":200.0,"rejection_close":195.0,"timestamp":"2026-08-21T10:00:00-04:00"},
        "major_swing_supports": [
            {"kind":"MAJOR SUPPORT TURNAROUND","level":90.0,"rejection_close":91.0,"timestamp":"2026-09-01T10:00:00-04:00"},
            {"kind":"GLOBAL MAJOR SUPPORT","level":80.0,"rejection_close":82.0,"timestamp":"2026-08-20T10:00:00-04:00"},
        ],
        "major_swing_resistances": [
            {"kind":"PREVIOUS MAJOR RUN-UP RESISTANCE","level":104.2,"rejection_close":103.8,"timestamp":"2026-09-02T10:00:00-04:00","prominence":8.0},
            {"kind":"GLOBAL MAJOR RESISTANCE","level":200.0,"rejection_close":195.0,"timestamp":"2026-08-21T10:00:00-04:00","prominence":0.0},
        ],
    }
    major_plan, chosen_res, support_turn = _select_major_short_plan(100.0, 101.0, structure, 0.20)
    assert major_plan is not None and chosen_res is not None and support_turn is not None
    assert abs(float(chosen_res["level"]) - 104.2) < 1e-9
    assert abs(float(support_turn["level"]) - 90.0) < 1e-9
    assert major_plan["valid_2r"] is True
    assert float(major_plan["target_2r_range_low"]) >= 90.0
    assert float(major_plan["target_2r_range_high"]) >= float(major_plan["target_2r_range_low"])

    # If every logical resistance requires reward below support, expose the support
    # limit and do not print a fake major 2R target.
    limited_structure = {
        **structure,
        "major_swing_resistances": [
            {"kind":"PREVIOUS MAJOR RUN-UP RESISTANCE","level":120.0,"rejection_close":118.0,"timestamp":"2026-09-02T10:00:00-04:00","prominence":8.0},
        ],
        "major_resistance": {"kind":"MAJOR RESISTANCE","level":120.0,"rejection_close":118.0,"timestamp":"2026-09-02T10:00:00-04:00"},
    }
    limited, chosen_res2, support_turn2 = _select_major_short_plan(100.0, 101.0, limited_structure, 0.20)
    assert limited is not None and chosen_res2 is not None and support_turn2 is not None
    assert limited["valid_2r"] is False
    assert limited["target_2r_range_low"] is None and limited["target_2r_range_high"] is None
    assert limited["target_constraint"] == "NO VALID MAJOR 2R BEFORE SUPPORT"
    assert float(limited["target_floor"]) == 90.0

    print("V47 Candle Volume major-short support-constrained 2R self-test: PASSED")

if __name__ == "__main__":
    main()
