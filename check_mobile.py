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
        "Dockerfile","render.yaml","requirements.txt","release_manifest.json","frontend_bundle.py"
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
    print(f"Embedded frontend recovery: OK ({len(created)} files)")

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

    source=(BASE/"server.py").read_text(encoding="utf-8")
    for route in ["/api/health","/api/momentum","/api/risk/position","/api/sabio/analyze","/api/macd/test","/api/macd/replay"]:
        assert route in source
    print("API route hooks: OK")

    print("Swing Score Pro Mobile Standalone checks passed.")

if __name__=="__main__":
    main()
