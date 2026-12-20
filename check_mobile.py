from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

BASE=Path(__file__).resolve().parent

def main():
    py_files=sorted(BASE.glob("*.py"))
    for p in py_files:
        ast.parse(p.read_text(encoding="utf-8"),filename=p.name)
    print(f"Python syntax: {len(py_files)} files OK")

    manifest=json.loads((BASE/"web"/"manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["display"]=="standalone"
    assert len(manifest["icons"])>=2
    print("PWA manifest: OK")

    required=[
        "web/index.html","web/service-worker.js","web/assets/app.js","web/assets/app.css",
        "web/assets/icon-192.png","web/assets/icon-512.png",
        "Dockerfile","render.yaml","requirements.txt","release_manifest.json","frontend_bundle.py","price_provider.py","gex_engine.py","volume_positioning.py","pressure_selftest.py","bounce_ladder.py","bounce_selftest.py","cascade_backtest.py","volume_candle_profile.py","volume_candle_selftest.py","timeframe_engine.py"
    ]
    for name in required:
        assert (BASE/name).exists(),name
    print("PWA/deployment files: OK")

    from frontend_bundle import ensure_frontend
    import tempfile, shutil
    temp_web = Path(tempfile.mkdtemp(prefix="ssp_frontend_test_")) / "web"
    created = ensure_frontend(temp_web)
    assert (temp_web/"assets"/"app.js").exists()
    assert (temp_web/"assets"/"app.css").exists()
    assert (temp_web/"index.html").exists()
    shutil.rmtree(temp_web.parent, ignore_errors=True)
    print(f"Versioned frontend assets: OK ({len(created)} files)")

    # Offline regression checks do not need Yahoo network access.
    import sys, types
    if "yfinance" not in sys.modules:
        sys.modules["yfinance"] = types.ModuleType("yfinance")

    from position_drawdown import calculate_trim_plan, calculate_buy_price_drawdown_scenario
    r=calculate_trim_plan(
        100,50,50,49,52,0,20,50,10,
        account_total=10000,account_high_water_mark=10000
    )
    assert r["drawdown_budget"]==1000.0
    assert r["position_allocation_pct"]==50.0
    b=calculate_buy_price_drawdown_scenario(100,50,50,10000,10000,10,30)
    assert b["max_shares_keep_now"]==66
    assert b["shares_to_trim_now"]==34
    print("Whole-account / buy-price risk math: OK")

    from macd_engine import profile_from_historical_replay
    replay={
      "basis":"ATR normalized","ticker":"TEST","requested_timestamp":"2026-01-01T10:00:00-05:00",
      "timeframes":[{
        "timeframe":"1h","fast":12,"slow":26,"signal_length":9,"lookback":3,
        "macd":-1.5,"signal":-1.6,"hist":0.1,"macd_change":0.2,"hist_change":0.08,
        "macd_direction":"RISING","hist_direction":"RISING",
        "above_zero":False,"above_signal":True,"cross":"NONE","cross_bars_ago":None
      }]
    }
    profile=profile_from_historical_replay(replay,tolerance_pct=15)
    assert profile["timeframes"]["1h"]["enabled"] is True
    assert profile["timeframes"]["1h"]["macd_range"][0] < -1.5 < profile["timeframes"]["1h"]["macd_range"][1]
    print("Historical MACD capture: OK")

    provider=(BASE/"price_provider.py").read_text(encoding="utf-8")
    desk=(BASE/"web"/"assets"/"desk.js").read_text(encoding="utf-8")
    js=(BASE/"web"/"assets"/"app.js").read_text(encoding="utf-8")
    html=(BASE/"web"/"index.html").read_text(encoding="utf-8")
    assert "Manual only" in provider and "Prefer live; manual fallback" in provider
    source=(BASE/"server.py").read_text(encoding="utf-8")
    catalog=(BASE/"product_catalog.py").read_text(encoding="utf-8")
    assert all("sabio" not in asset.lower() for asset in (html, js, desk, source, catalog))
    assert "rManualPrice" in js
    for page in ("risk", "exit"):
        assert f'data-page="{page}"' in html and f'toolButton("{page}",' in js
    assert '["saved","Saved plays"]' in desk
    print("Mobile planning tools and manual price controls: OK")

    for route in ["/api/health","/api/momentum","/api/risk/position","/api/timeframes/analyze","/api/candle-volume/analyze","/api/candle-volume/live-rr","/api/candle-volume/pattern-live","/api/pressure/analyze","/api/exit/auto","/api/exit/manual","/api/pressure/cascade","/api/pressure/cascade-autofill","/api/pressure/cascade-backtest","/api/pressure/stack-tracker","/api/bounce/analyze","/api/bounce/market-stack","/api/inverse/chart","/api/gex/analyze","/api/macd/live-overlay","/api/macd/test","/api/macd/replay"]:
        assert route in source
    print("API route hooks: OK")

    volume=(BASE/"volume_positioning.py").read_text(encoding="utf-8")
    assert "target_1_5r" in volume and "target_2r" in volume
    assert "pressure_clusters" in volume and "estimated_high_shorts_stop" in volume
    assert "renderPressure" in js
    assert "/api/pressure/analyze" in source and "/api/pressure/cascade" in source and "/api/pressure/cascade-autofill" in source and "/api/pressure/stack-tracker" in source
    print("V35 Volume Pressure hooks: OK")

    from pressure_selftest import run as pressure_test
    pressure_test()

    bounce=(BASE/"bounce_ladder.py").read_text(encoding="utf-8")
    assert "rr_1_5" in bounce and "rr_2_0" in bounce and "theoretical_bounces" in bounce
    assert "renderBounce" in js and "/api/bounce/analyze" in source
    from bounce_selftest import run as bounce_test
    bounce_test()
    print("V36 Bounce Ladder hooks: OK")
    assert "analyze_bounce_cascade_profile" in bounce
    assert "browserCascadeSpecs" in js and "bounceCascadeBlock" in js
    assert "pressureCascadePresets" in js and "Saved Cascade profile" in js
    print("V56 Bounce Ladder shared cascade-profile hooks: OK")

    assert "analyze_bounce_market_stack" in bounce and "BOUNCE_STACK_PRESETS" in bounce
    assert "/api/bounce/market-stack" in source and "Market Stack" in js and "Fall-Off" in js and "Squeeze" in js
    assert "download_subminute" in bounce and "guide_resolution" in bounce
    gex61=(BASE/"gex_engine.py").read_text(encoding="utf-8")
    assert "analyze_xauusd_options_reference" in gex61 and "reference_only" in gex61 and "GLD" in gex61 and "gold ETF options proxy fallback" in gex61
    assert "Call wall" in js and "Put wall" in js and "Options walls" in js
    print("V60/V61 Bounce Market Stack + XAUUSD gold-options reference hooks: OK")
    inverse=(BASE/"inverse_chart.py").read_text(encoding="utf-8")
    assert "mirror_ohlc" in inverse and "load_chart_frame" in inverse and "SUPPORTED_TIMEFRAMES" in inverse
    assert "/api/inverse/chart" in source and "renderInverse" in js and "candleSvg" in js and "page-inverse" in html
    print("V62 Inverse Chart hooks: OK")

    product=(BASE/"product_catalog.py").read_text(encoding="utf-8")
    health_mod=(BASE/"app_health.py").read_text(encoding="utf-8")
    index=(BASE/"web"/"index.html").read_text(encoding="utf-8")
    assert all(x in index for x in ["Discover","Analyze","Plan","Learn","System"])
    assert "/api/product/catalog" in source and "/api/data-health/{ticker}" in source
    assert "Strategy Center" in js and "renderGex" in js and "renderHealth" in js
    assert "STRATEGY_PRESETS" in product and "run_symbol_health" in health_mod
    print("V64 product navigation / left drawer / Data Health hooks: OK")

    candle=(BASE/"volume_candle_profile.py").read_text(encoding="utf-8")
    assert "recommend_structure_timeframe" in candle and "green_profile" in candle and "red_profile" in candle
    assert "renderCandleVolume" in js and "/api/candle-volume/analyze" in source
    assert "renderTimeframes" in js and "/api/timeframes/analyze" in source
    from volume_candle_selftest import main as candle_test
    candle_test()
    assert "positioning_2r" in candle and "stacked_order_clusters" in candle
    assert "Estimated 2R stop / TP positioning" in js
    print("V38 Candle Volume positioning + manual-price timeframe hooks: OK")

    live_rr=(BASE/"volume_rr_live.py").read_text(encoding="utf-8")
    assert "analyze_live_volume_rr" in live_rr and "10m" in live_rr and "MAJOR_TIMEFRAMES" in live_rr
    assert "new_seller_2r" in live_rr and "low_seller_stop_band" in live_rr and "low_seller_tp_band" in live_rr
    assert "/api/candle-volume/live-rr" in source and "live multi-timeframe 2r incentive tracker" in js.lower()
    assert "New 2R seller" in js and "Low sellers / late shorts" in js
    from volume_rr_live_selftest import main as live_rr_test
    live_rr_test()
    print("V40 live 2R fresh-seller + low-seller hooks: OK")

    pattern=(BASE/"candle_pattern_live.py").read_text(encoding="utf-8")
    assert "analyze_live_candle_pattern" in pattern and "build_pattern_plan" in pattern
    assert "buyer_major_risk" in pattern and "buyer_minor_risk" in pattern
    assert "seller_major_risk" in pattern and "seller_minor_risk" in pattern
    assert "/api/candle-volume/pattern-live" in source and "Candle-by-Candle Pattern Engine" in js
    from candle_pattern_selftest import main as pattern_test
    pattern_test()
    print("V41 candle-by-candle pattern hooks: OK")

    css=(BASE/"web"/"assets"/"app.css").read_text(encoding="utf-8")
    assert "money(v,p=2)" in js
    assert "toFixed(2)" in js and "actualStep" in js
    assert "overflow-wrap:anywhere" in css and "font-variant-numeric:tabular-nums" in css
    print("V42 two-decimal responsive UI hooks: OK")

    assert "Key terms / what the numbers mean" in js
    assert "Major Buyer Risk" in js and "Minor Seller Risk" in js
    assert "Down Flip" in js and "Pattern Score" in js
    assert "swing-score-mobile-v67.2" in (BASE/"web"/"service-worker.js").read_text(encoding="utf-8")
    for name in ("perp-volume.js", "perp-volume.css"):
        assert name in (BASE/"web"/"service-worker.js").read_text(encoding="utf-8")
        assert name in (BASE/"web"/"index.html").read_text(encoding="utf-8")
    assert '#volume' in js and 'Hosted.pauseVolume()' in js
    print("V67.2 perpetual volume and mobile reading guide hooks: OK")

    assert "ZONE_SCHEMA_VERSION = 2" in volume
    assert "normalize_pressure_zone" in volume and "summarize_zone_context" in volume
    assert "strength" in candle and "schema_version" in candle
    assert "volume_pressure_bias" in pattern and "pressure_zone_context" in pattern
    assert "strength ${num(n.strength,0)}/100" in js
    print("V44 pressure-zone schema + Pattern/Candle Volume compatibility hooks: OK")

    live_macd=(BASE/"live_macd_overlay.py").read_text(encoding="utf-8")
    assert "analyze_live_macd_overlay" in live_macd and "ensure_tiingo_stream" in live_macd
    assert "/api/macd/live-overlay" in source and "Live multi-timeframe MACD overlay" in js
    assert all(tf in live_macd for tf in ["5s","10s","30s","1m","2m","3m","5m","10m","15m","30m","1h","4h","1D"])
    from live_macd_overlay_selftest import main as live_macd_test
    live_macd_test()
    print("V45 Live MACD Overlay hooks: OK")

    assert "Detailed Volume Pressure guide" in js
    assert "Detailed Candle Volume guide" in js
    assert "Pressure Score" in js and "Zone Strength" in js
    assert "Strict LONG 2R" in js and "Flip / Spike Zone" in js
    print("V46 Candle Volume / Volume Pressure guide hooks: OK")

    vc=(BASE/"volume_candle_profile.py").read_text(encoding="utf-8")
    assert "_select_major_short_plan" in vc and "major_swing_resistances" in vc and "major_swing_supports" in vc
    assert "NO VALID MAJOR 2R BEFORE SUPPORT" in vc
    assert "prior major run-up resistance" in js.lower()
    from volume_candle_selftest import main as v47_volume_test
    v47_volume_test()
    print("V47 Candle Volume major-short 2R support-floor hooks: OK")

    vp=(BASE/"volume_positioning.py").read_text(encoding="utf-8")
    assert "simulate_stack_conversion_cascade" in vp
    assert "/api/pressure/cascade","/api/pressure/stack-tracker" in source
    assert "Stack Conversion Cascade" in js and "pressureCascadeSvg" in js
    from pressure_selftest import run as pressure_v48_test
    pressure_v48_test()
    print("V48 Volume Pressure stack-conversion cascade hooks: OK")

    vp49=(BASE/"volume_positioning.py").read_text(encoding="utf-8")
    assert "analyze_multitimeframe_stack_conversions" in vp49
    assert "STACK_TIMEFRAMES" in vp49 and "weighted_stop_clusters" in vp49
    assert "/api/pressure/stack-tracker" in source
    assert "Real-time falloff" in js and "runPressureStackTracker" in js
    from pressure_selftest import run as pressure_v49_test
    pressure_v49_test()
    print("V49 multi-timeframe weighted stop / stack falloff hooks: OK")

    vp50=(BASE/"volume_positioning.py").read_text(encoding="utf-8")
    assert "simulated_candles" in vp50 and "active_cohorts_end" in vp50
    assert "1h" in vp50 and "4h" in vp50
    assert "pressureCascadeCandleSvg" in js
    assert "pcStages" in js and "pcPathMode" in js and "pcReversal" in js
    from pressure_selftest import run as pressure_v50_test
    pressure_v50_test()
    print("V50 path-aware unlimited-stage / candlestick cascade hooks: OK")

    vp51=(BASE/"volume_positioning.py").read_text(encoding="utf-8")
    assert "autofill_stack_cascade_standard" in vp51 and "CASCADE_STANDARD_RISK_LADDER" in vp51
    assert "/api/pressure/cascade-autofill" in source
    assert "Standard · 33% Liquidity" in js and "pressureCascadePresets" in js
    assert "pcApplyAuto" in js and "pcSavePreset" in js and "pcLoadPreset" in js
    from pressure_selftest import run as pressure_v51_test
    pressure_v51_test()
    print("V51 cascade 33% auto-fill + preset hooks: OK")

    exitmod=(BASE/"exit_calculator.py").read_text(encoding="utf-8")
    assert "build_auto_exit_suite" in exitmod and "build_manual_exit_plan" in exitmod
    assert "AUTO_WEIGHTS" in exitmod and "0.66" in exitmod
    assert "/api/exit/auto" in source and "/api/exit/manual" in source
    assert "renderExit" in js and "page-exit" in (BASE/"web"/"index.html").read_text(encoding="utf-8")
    assert "NO_BREAKOUT" in js and "BREAKOUT" in js and "66% line" in js
    from exit_calculator_selftest import run as exit_v52_test
    exit_v52_test()
    print("V52 EXIT Calculator hooks: OK")

    vp53=(BASE/"volume_positioning.py").read_text(encoding="utf-8")
    assert "_cascade_incentive_context" in vp53 and "_cascade_stage_incentive_score" in vp53
    assert "retrace_33_price" in vp53
    assert "side_incentive_score" in vp53 and "target_risk_ladder_pct" in vp53
    assert "33% retrace" in js and "Risk target" in js
    from pressure_selftest import run as pressure_v53_test
    pressure_v53_test()
    print("V53 incentive-weighted 33% retrace / stall-risk hooks: OK")

    md55=(BASE/"market_data.py").read_text(encoding="utf-8")
    pp55=(BASE/"price_provider.py").read_text(encoding="utf-8")
    lm55=(BASE/"live_macd_overlay.py").read_text(encoding="utf-8")
    assert "datafeed.dukascopy.com/datafeed" in md55
    assert "BID_candles_min_1.bi5" in md55 and "BID_candles_hour_1.bi5" in md55 and "BID_candles_day_1.bi5" in md55
    assert "_dukascopy_xau_download" in md55 and "_decode_duka_ticks" in md55
    assert "futures_proxy_used" in md55 and "paid_provider_required" in md55
    assert "Yahoo and GC=F are intentionally disabled for XAUUSD" in pp55
    assert "_dukascopy_spot_worker" in lm55 and "OANDA / Tiingo FX / Dukascopy fallback" in lm55
    assert "_canonical_ticker" in lm55 and "_source_label" in lm55
    assert "def canonical_ticker" in source and "normalize_symbol" in source
    assert '"GC=F"' in md55 and "is_yahoo_gold_futures" in md55 and '"GOLD"' not in md55.split("_SPOT_GOLD_ALIASES",1)[1].split("}",1)[0]
    print("V58 dual gold routing: XAUUSD=Dukascopy, GC=F=Yahoo, GOLD=Yahoo equity: OK")

    cb=(BASE/"cascade_backtest.py").read_text(encoding="utf-8")
    assert "60% train / 20% validation / 20% untouched chronological test" in cb
    assert "should_apply_tuned" in cb and "modeled_conversion_points" in cb
    assert "continuation_reserve_factor" in vp53 and "min_reversal_cluster_share" in vp53 and "sequential_confirmation" in vp53
    assert "_cascade_effective_risk_ladder" in vp53 and "target_atr_fraction" in vp53
    assert "/api/pressure/cascade-backtest" in source
    assert "pcBacktestXau" in js and "pcAtrPct" in js and "pcSequential" in js
    assert "xau_atr_fraction" in source and "calibration_timeframe" in source
    print("V57 XAUUSD cascade walk-forward / volatility-normalized prediction hooks: OK")

    print("Swing Score Pro Mobile Standalone checks passed.")

if __name__=="__main__":
    main()
